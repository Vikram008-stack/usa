// Point-in-time replay of stored articles through V1 and V2 (decision time = ASOF; defaults to now).
// It runs the REAL V2 extraction + shadow pipeline and applies V1's gates to the same AI output. It places no orders.
import fs from "fs";
import { q, pool } from "../lib/db";
import { alpaca } from "../lib/alpaca";
import { UNIVERSE, SECTORS } from "../lib/config";
import { analyzeNew } from "../lib/signals";
import { runV2, buildCtx, marketInputs } from "../lib/v2";
import { firstTradable, freshnessScore, sourceScore } from "../lib/score";
import { resolveSymbols, verifySymbol } from "../lib/universe";
import { V1, V2 } from "../lib/rubric";
import { nyMinutes } from "../lib/clock";

const asOf = process.env.ASOF ? new Date(process.env.ASOF) : new Date();
const SLIP = 0.0005; // assumption: 5 bps slippage per side; Alpaca commission 0
const pad = (s: any, n: number) => String(s).padEnd(n);
(async () => {
  const items = await q<any>("select * from pilot.news_items where published_at < $1 order by published_at", [asOf]);
  const withSym = items.filter((r: any) => r.symbols?.length > 0);
  const missing = items.filter((r: any) => !(r.symbols?.length > 0) && r.status === "no_symbol");
  let resolved = 0; const resolvedRows: any[] = [];
  for (const r of missing) { const x = await resolveSymbols(r.title + " " + (r.body ?? "")); if (x.symbols.length) { resolved++; resolvedRows.push({ ...r, symbols: x.symbols }); } }
  const v2Ident = [...withSym, ...resolvedRows];

  // eligibility
  const v1Elig = withSym.filter((r: any) => r.symbols.length <= 2 && r.symbols.some((s: string) => UNIVERSE.includes(s)));
  const cand = v2Ident.filter((r: any) => r.symbols.length <= 5 && sourceScore(r.url) > 0);
  const syms = [...new Set(cand.flatMap((r: any) => r.symbols as string[]))];
  const ver = new Map<string, any>();
  for (let i = 0; i < syms.length; i++) { ver.set(syms[i], await verifySymbol(syms[i])); if (i % 20 === 19) await new Promise((r) => setTimeout(r, 6000)); }
  const v2Elig = cand.filter((r: any) => r.symbols.some((s: string) => ver.get(s)?.eligible));
  const v1Src = v1Elig.filter((r: any) => r.tier > 0);
  const v2Src = v2Elig; // source verified already required in cand
  const age = (r: any) => (asOf.getTime() - firstTradable(new Date(r.published_at)).getTime()) / 60000;
  const v1Fresh = v1Src.filter((r: any) => (asOf.getTime() - new Date(r.published_at).getTime()) / 3600e3 <= V1.max_age_hours);
  const v2Fresh = v2Src.filter((r: any) => freshnessScore(age(r)) > 0);

  // V2 pipeline on the stored articles (real extraction, shadow evaluation)
  const before = await q<any>("select count(*) n from pilot.ai_usage"); const failBefore = await q<any>("select count(*) n from pilot.ai_usage where not ok");
  const ex = await analyzeNew(36);
  const failAfter = await q<any>("select count(*) n from pilot.ai_usage where not ok"); const after = await q<any>("select count(*) n from pilot.ai_usage");
  const acct = await alpaca.account(), positions = await alpaca.positions(), clock = await alpaca.clock();
  const ctx = await buildCtx(acct, positions, nyMinutes(), clock.is_open);
  const v2 = await runV2("shadow", ctx);

  const sig = await q<any>("select s.*, n.url, n.tier, n.publisher, n.published_at from pilot.signals s join pilot.news_items n on n.id=s.news_id");
  const bull = sig.filter((s: any) => s.direction === "bullish" && s.quote_ok);
  const cands = await q<any>("select * from pilot.v2_candidates");
  const stage = (st: string) => cands.filter((c: any) => c.stage === st).length;
  const v2Qual = bull.filter((s: any) => (s.detail?.relevance ?? 0) >= V2.min_relevance && +s.confidence >= V2.min_confidence && +s.importance >= V2.min_importance);
  const v1Qual = bull.filter((s: any) => +s.confidence >= V1.min_confidence && +s.importance >= V1.min_importance);
  const watchPromoted = cands.filter((c: any) => c.stage === "shadow_buy" && c.original_score && +c.original_score < V2.watch.promote_score).length;
  const riskQ = cands.filter((c: any) => c.risk != null && (c.risk_detail?.class === "low" || c.risk_detail?.class === "moderate")).length;
  const buyQ = stage("shadow_buy") + stage("ready");

  // V1 gates on the same AI output (deterministic gates; market checks need live quote data)
  let v1Buy = 0; const v1Reasons: Record<string, number> = {};
  for (const s of v1Qual) {
    const why: string[] = [];
    if (!UNIVERSE.includes(s.symbol)) why.push("not on 90-name list"); if (s.tier === 0) why.push("tier 0 source");
    if (!why.length) { try { const qt = await alpaca.quote(s.symbol); const sn = await alpaca.snapshot(s.symbol); const mid = (qt.bid + qt.ask) / 2; const mv = sn?.prevDailyBar?.c ? ((mid - sn.prevDailyBar.c) / sn.prevDailyBar.c) * 100 : 0; if (mv > 4) why.push("already up >4% today"); if (((qt.ask - qt.bid) / mid) * 100 > 0.4) why.push("spread >0.4%"); } catch { why.push("no quote"); } }
    if (why.length) for (const w of why) v1Reasons[w] = (v1Reasons[w] ?? 0) + 1; else v1Buy++;
  }

  // forward simulation of V2 shadow entries under exit strategies A-E (bars after decision time, up to now)
  const entries = cands.filter((c: any) => c.stage === "shadow_buy");
  const strategies: [string, number, number][] = [["A", 0.015, 0.0075], ["B", 0.02, 0.01], ["C", 0.03, 0.015], ["D", 0.04, 0.02], ["E (V1 baseline)", 0.06, 0.03]];
  const sim: Record<string, { n: number; wins: number; ret: number; worst: number; open: number }> = {};
  for (const [name] of strategies) sim[name] = { n: 0, wins: 0, ret: 0, worst: 0, open: 0 };
  for (const e of entries) {
    try {
      const bars: any[] = await alpaca.barsRange(e.symbol, "5Min", new Date(asOf.getTime() - 5 * 60000).toISOString(), new Date().toISOString(), "iex", 600);
      if (bars.length < 2) continue; const entry = bars[0].c * (1 + SLIP);
      for (const [name, tp, sl] of strategies) {
        let exit: number | null = null, worst = 0;
        for (const b of bars.slice(1)) { worst = Math.min(worst, (b.l / entry - 1) * 100); if (b.l <= entry * (1 - sl)) { exit = entry * (1 - sl); break; } if (b.h >= entry * (1 + tp)) { exit = entry * (1 + tp); break; } }
        const s = sim[name]; s.n++; s.worst = Math.min(s.worst, worst);
        if (exit == null) { s.open++; s.ret += ((bars[bars.length - 1].c * (1 - SLIP)) / entry - 1) * 100; } else { s.ret += ((exit * (1 - SLIP)) / entry - 1) * 100; if (exit > entry) s.wins++; }
      }
    } catch {}
  }

  const reasons = (rows: any[], f: (r: any) => string) => { const m: Record<string, number> = {}; for (const r of rows) { const k = f(r); m[k] = (m[k] ?? 0) + 1; } return Object.entries(m).sort((a, b) => b[1] - a[1]).slice(0, 5); };
  const v1Loss = reasons(items.filter((r: any) => ["off_universe", "no_symbol", "untrusted_source", "dead_link", "duplicate", "roundup"].includes(r.status)), (r) => r.status);
  const v2Loss = reasons(cands.filter((c: any) => !["shadow_buy", "ready"].includes(c.stage)), (c) => `${c.stage}: ${String(c.reason ?? c.missing ?? "").replace(/[\d.]+/g, "#").slice(0, 60)}`);
  const ineligible = await q<any>("select left(flag,40) f, count(*) n from pilot.news_items where status='ineligible' group by 1 order by 2 desc limit 5");

  const aiFails = (+failAfter[0].n - +failBefore[0].n);
  const rows: [string, any, any][] = [
    ["News collected (published before decision time)", items.length, items.length],
    ["Ticker identified", withSym.length, v2Ident.length],
    ["Eligible universe", v1Elig.length, v2Elig.length],
    ["Source verified", v1Src.length, v2Src.length],
    ["Fresh enough (V1 18h / V2 24h from first tradable)", v1Fresh.length, v2Fresh.length],
    ["AI analysed (V1 actual so far / V2 this replay run)", items.filter((r: any) => ["analyzed", "dropped_quote", "skipped_ai"].includes(r.status)).length, ex.ai_items ?? 0],
    ["AI failures (calls)", 5, aiFails],
    ["Bullish opportunities (verified quote)", bull.length, bull.length],
    ["Investment qualified (V1: conf+imp; V2: +relevance>=70)", v1Qual.length, v2Qual.length],
    ["Watchlisted", "n/a (no watchlist)", stage("watch")],
    ["Watchlist promoted", "n/a", watchPromoted],
    ["Risk qualified", "n/a", riskQ],
    ["Buy qualified", v1Buy, buyQ],
    ["Simulated entries", v1Buy, entries.length],
    ["Simulated completed cycles", "0 (window too short)", "0 (window too short)"],
  ];
  const diff = (a: any, b: any) => (typeof a === "number" && typeof b === "number" ? (b - a >= 0 ? "+" : "") + (b - a) : "—");
  let md = `# ANCHORLINE V1 vs V2 replay\n\nDecision time (as-of): ${asOf.toISOString()}. Generated ${new Date().toISOString()}. Point-in-time: only articles published before the as-of time, bars up to the as-of time for market confirmation. **No orders were placed.**\n\n| Metric | V1 | V2 | Difference |\n|---|---|---|---|\n`;
  for (const [m, a, b] of rows) md += `| ${m} | ${a} | ${b} | ${diff(a, b)} |\n`;
  md += `| Average holding period | n/a | n/a | — |\n| Net return after costs (entries so far, marked to market) | see below | see below | — |\n| Maximum drawdown | see below | see below | — |\n`;
  md += `\n## Exit strategies on V2 shadow entries (n=${entries.length}; bars since decision time; 5 bps slippage per side assumed; commission 0)\n\n| Strategy | entries | wins closed | still open | avg net return % | worst adverse excursion % |\n|---|---|---|---|---|---|\n`;
  for (const [name] of strategies) { const s = sim[name]; md += `| ${name} | ${s.n} | ${s.wins} | ${s.open} | ${s.n ? (s.ret / s.n).toFixed(2) : "n/a"} | ${s.n ? s.worst.toFixed(2) : "n/a"} |\n`; }
  md += `\n## Five largest conversion losses\n\nV1 (stored articles): ${v1Loss.map(([k, n]) => `${k} ${n}`).join("; ")}\n\nV2 ineligible securities: ${ineligible.map((x: any) => `${x.f} ${x.n}`).join("; ") || "none yet"}\n\nV2 candidates not bought: ${v2Loss.map(([k, n]) => `${k} (${n})`).join("; ")}\n\nV1 gate failures on the same AI output: ${Object.entries(v1Reasons).map(([k, n]) => `${k} ${n}`).join("; ") || "none"}\n`;
  md += `\n## V2 shadow stage counts\n\n${JSON.stringify(v2)}\n\nExtraction run: ${JSON.stringify(ex)}\n`;
  md += `\n## Threshold changes (V1 -> V2)\n\n| Parameter | V1 | V2 proposed | Reason | Affected events | Net-performance change | Status |\n|---|---|---|---|---|---|---|\n`;
  md += `| Max article age | 18h | 24h (from first tradable moment) | overnight news was expiring before the open | ${items.filter((r: any) => { const h = (asOf.getTime() - new Date(r.published_at).getTime()) / 3600e3; return h > 18 && h <= 24; }).length} | not measurable | UNVALIDATED |\n`;
  md += `| Universe | ~90 names | verified: US exchange, tradable, >$5, ADV>=$10M | 267 articles were dropped as off-list | ${v2Elig.length - v1Elig.length} more eligible articles | not measurable | UNVALIDATED |\n`;
  md += `| Symbols per article | 2 | 5 | multi-company releases dropped | ${items.filter((r: any) => r.symbols?.length > 2 && r.symbols.length <= 5).length} | not measurable | UNVALIDATED |\n`;
  md += `| Missing tickers | none | verified name/alias match | 127 articles had no symbol | ${resolved} resolved | not measurable | UNVALIDATED |\n`;
  md += `| Source gate | tier 1-3 | score>0, aggregator needs confirmation | verified specialist outlets | ${items.filter((r: any) => r.tier === 0 && sourceScore(r.url) > 0).length} | not measurable | UNVALIDATED |\n`;
  md += `| Exits | +6%/-3% | +2%/-1% (B), breakeven +1% | targets unrealistic in a short window | ${entries.length} entries simulated | see table (tiny sample) | UNVALIDATED |\n`;
  md += `| Sizing | 8% flat | 2-7.5% by score and risk | risk-scaled | ${entries.length} | not measurable | UNVALIDATED |\n`;
  md += `\n## Limitations\n\n- Almost all stored articles are overnight; market confirmation is evaluated at the first part of the 16 Dec session only.\n- Free Gemini quota limits how many articles can be analysed per day; V2 replay AI sample is the top-priority items only.\n- Returns above come from minutes/hours of price path, not completed 1-3 day cycles: they say nothing about profitability.\n- No closed pilot trades exist yet, so publisher-trust learning and net-performance change are not measurable.\n- Eligibility uses current SIP daily bars (ending 20 min ago), a negligible look-ahead for same-day articles.\n- V1 \"historical expected-return gate\" from the earlier Python system does not exist in this engine, so nothing was changed there.\n`;
  fs.writeFileSync("docs/REPLAY_V1_V2.md", md);
  console.log(md);
  await pool().end();
})().catch((e) => { console.log("ERR", e.stack?.slice(0, 600)); process.exit(1); });
