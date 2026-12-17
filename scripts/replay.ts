// V1 vs V2 vs V3 replay on IDENTICAL stored news/AI signals and IDENTICAL point-in-time market data (5-min IEX bars, SPY benchmark).
// Decision times are on a fixed grid on 16 Dec 2026; every version is evaluated at each time (watchlist reassessment). Places no orders.
import fs from "fs";
import { q, pool } from "../lib/db";
import { alpaca } from "../lib/alpaca";
import { UNIVERSE } from "../lib/config";
import { applyProfile, profile, V1, V2, EXIT_STRATEGIES, SETS } from "../lib/rubric";
import { allocation, band, firstTradable, freshnessScore, marketScore, needsConfirmation, opportunityScore, rankScore, riskClass, riskScore, sourceScore } from "../lib/score";
import { marketInputs } from "../lib/v2";
import { verifySymbol } from "../lib/universe";
import { trustOf } from "../lib/trust";

const DAY = process.env.DAY ?? "2026-12-16";
const GRID = (process.env.GRID ?? "15:00,16:30,18:00,19:30").split(",").map((h) => new Date(`${DAY}T${h}:00Z`));
const SLIP = 0.0005, EQ = 100000;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const pct = (a: number, b: number) => (b ? ((a / b) * 100).toFixed(1) + "%" : "n/a");

type Entry = { rubric: string; sym: string; at: Date; px: number; size: number; band: string; score: number };

(async () => {
  const items = await q<any>("select * from pilot.news_items");
  const sigs = await q<any>("select s.*, n.url, n.evidence_url, n.publisher, n.published_at, n.tier from pilot.signals s join pilot.news_items n on n.id=s.news_id where s.quote_ok");
  const analysed = items.filter((r: any) => ["analyzed", "dropped_quote", "skipped_ai"].includes(r.status)).length;
  const eligibleArticles = items.filter((r: any) => ["new", "analyzed", "dropped_quote", "skipped_ai", "ineligible"].includes(r.status) && r.symbols?.length).length;

  const bars = new Map<string, any[]>(); const getBars = async (s: string) => { if (!bars.has(s)) { bars.set(s, await alpaca.barsRange(s, "5Min", new Date(new Date(DAY + "T13:00:00Z").getTime()).toISOString(), new Date().toISOString(), "iex", 1000)); await sleep(150); } return bars.get(s)!; };
  const ver = new Map<string, any>(); const vf = async (s: string) => { if (!ver.has(s)) ver.set(s, await verifySymbol(s)); return ver.get(s); };
  const dailyVol = async (s: string) => { const b: any[] = await alpaca.barsRange(s, "1Day", new Date(new Date(DAY).getTime() - 45 * 864e5).toISOString(), new Date(new Date(DAY).getTime() - 3600e3).toISOString(), "sip", 40); const r: number[] = []; for (let i = 1; i < b.length; i++) r.push((b[i].c / b[i - 1].c - 1) * 100); const t = r.slice(-20); if (t.length < 3) return 2; const m = t.reduce((a, c) => a + c, 0) / t.length; return Math.sqrt(t.reduce((a, c) => a + (c - m) ** 2, 0) / (t.length - 1)); };

  // ------- per-version funnel -------
  type F = { cand: number; minsOk: number; reachedScore: number; qualifiedScore: number; reachedRisk: number; riskOk: number; watchEver: number; watchPromoted: number; entries: Entry[]; reasons: Record<string, number> };
  const funnel: Record<string, F> = {};
  const mkF = (): F => ({ cand: 0, minsOk: 0, reachedScore: 0, qualifiedScore: 0, reachedRisk: 0, riskOk: 0, watchEver: 0, watchPromoted: 0, entries: [], reasons: {} });
  const why = (f: F, k: string) => (f.reasons[k] = (f.reasons[k] ?? 0) + 1);

  // V2 and V3 (identical inputs, different parameter sets)
  for (const name of ["v2", "v3"] as const) {
    applyProfile(name); const f = (funnel[SETS[name].label] = mkF());
    const pool_ = sigs.filter((s: any) => s.direction === "bullish" || (V2.allow_mixed && ["mixed", "neutral"].includes(s.direction) && s.detail?.net_positive));
    f.cand = pool_.length; const done = new Set<string>(); const watched = new Set<string>(); const perDay: Record<string, number> = {};
    const evals = new Map<string, { score: number; why: string }>();
    for (const [gi, t] of GRID.entries()) {
      const cands: any[] = [];
      for (const s of pool_) {
        const key = s.news_id + "|" + s.symbol; if (done.has(key)) continue;
        if (new Date(s.published_at) > t) continue; // point-in-time: news must exist at decision time
        const det = s.detail ?? {}; const rel = +(det.relevance ?? 0);
        if (rel < V2.min_relevance || +s.confidence < V2.min_confidence || +s.importance < V2.min_importance) { if (gi === 0) why(f, "below AI minimums (relevance/confidence/importance)"); done.add(key); continue; }
        if (gi === 0 || !evals.has(key)) f.minsOk++;
        const src = Math.max(sourceScore(s.url), s.evidence_url ? sourceScore(s.evidence_url) : 0);
        if (src === 0) { why(f, "source not verified"); done.add(key); continue; }
        if (needsConfirmation(src)) { why(f, "aggregator without corroboration"); done.add(key); continue; }
        const v = await vf(s.symbol); if (!v.eligible) { why(f, "ineligible security"); done.add(key); continue; }
        const eff = firstTradable(new Date(s.published_at)); const fresh = freshnessScore((t.getTime() - eff.getTime()) / 60000);
        if (fresh === 0) { why(f, "news expired"); done.add(key); continue; }
        const mi = await marketInputs(s.symbol, eff, t); if (!mi) { why(f, "no valid market data at that time"); continue; }
        const mk = marketScore(mi);
        const score = opportunityScore({ importance: +s.importance * 10, source: src, confidence: +s.confidence * 100, relevance: rel, market: mk.score, freshness: fresh });
        const b = band(score); evals.set(key, { score, why: b });
        if (b === "skip") { why(f, `score below ${V2.bands.watch}`); continue; }
        if (b === "watch") { watched.add(key); f.watchEver++; continue; } // reassessed at the next grid time; score is never accumulated
        f.reachedScore++; if (watched.has(key)) f.watchPromoted++;
        // risk assessment (spread assumed 0.10% and quote fresh in replay; daily volatility, liquidity, category, confidence, market preserved)
        const dv = await dailyVol(s.symbol); f.reachedRisk++;
        const rk = riskScore({ dailyVolPct: dv, spreadPct: 0.1, advUsd: v.adv ?? 1e6, category: det.category ?? "G", confidence: +s.confidence, spyDayPct: 0, sectorExposurePct: 0, grossExposurePct: 0, quoteAgeS: 10, minutesToClose: 960 - (t.getUTCHours() * 60 + t.getUTCMinutes() - 300), jumpPct: 0 });
        const al = allocation(b, riskClass(rk.score));
        if (al === "reject") { why(f, "risk high"); done.add(key); continue; }
        if (al === "watch") { why(f, "risk elevated (reassess)"); continue; }
        f.riskOk++; cands.push({ s, key, score, b, al: al as number, rank: rankScore(score, rk.score, (await trustOf(s.publisher)).score), mi });
      }
      cands.sort((a, b) => b.rank - a.rank);
      for (const c of cands) {
        const day = t.toISOString().slice(0, 10); if ((perDay[day] ?? 0) >= V2.caps.max_new_per_day) { why(f, "8 new trades/day cap"); continue; }
        if (f.entries.filter((e) => !done.has("x")).length >= V2.caps.max_positions) { why(f, "10 positions cap"); continue; }
        const bs = (await getBars(c.s.symbol)).filter((x: any) => new Date(x.t) >= t); if (!bs.length) continue;
        f.entries.push({ rubric: SETS[name].label, sym: c.s.symbol, at: t, px: bs[0].c * (1 + SLIP), size: c.al, band: c.b, score: c.score });
        perDay[day] = (perDay[day] ?? 0) + 1; done.add(c.key);
      }
    }
  }
  // V1 gates on the same signals (day-move gate not reproducible point-in-time: V1 count is therefore an upper bound)
  { const f = (funnel.V1 = mkF()); const pool_ = sigs.filter((s: any) => s.direction === "bullish"); f.cand = pool_.length; const perDay: Record<string, number> = {};
    for (const s of pool_) {
      if (+s.confidence < V1.min_confidence || +s.importance < V1.min_importance) { why(f, "below AI minimums (conf 0.6 / importance 5)"); continue; } f.minsOk++;
      if (!UNIVERSE.includes(s.symbol)) { why(f, "not on 90-name list"); continue; } if (!s.tier) { why(f, "untrusted source"); continue; }
      f.reachedScore++; f.reachedRisk++; f.riskOk++;
      const t = GRID.find((g) => g > new Date(s.published_at)); if (!t || (new Date(s.published_at).getTime() < t.getTime() - 18 * 3600e3)) { why(f, "news older than 18h"); continue; }
      const day = t.toISOString().slice(0, 10); if ((perDay[day] ?? 0) >= V1.max_new_per_day) { why(f, "4 new trades/day cap"); continue; }
      const bs = (await getBars(s.symbol)).filter((x: any) => new Date(x.t) >= t); if (!bs.length) continue;
      f.entries.push({ rubric: "V1", sym: s.symbol, at: t, px: bs[0].c * (1 + SLIP), size: Math.min(0.1, V1.base_size * +s.confidence), band: "n/a", score: 0 }); perDay[day] = (perDay[day] ?? 0) + 1;
    } }

  // ------- exit simulation (strategies A/B/C, with and without +1% breakeven; V1 uses its own +6/-3) -------
  type Res = { n: number; done: number; open: number; wins: number; hold: number; retPct: number; pnl: number; mdd: number };
  const simulate = async (entries: Entry[], tp: number, sl: number, be: boolean): Promise<Res> => {
    const r: Res = { n: 0, done: 0, open: 0, wins: 0, hold: 0, retPct: 0, pnl: 0, mdd: 0 };
    const curves: { t: number; v: number }[][] = [];
    for (const e of entries) {
      const bs = (await getBars(e.sym)).filter((x: any) => new Date(x.t) >= e.at); if (bs.length < 2) continue; r.n++;
      let stop = e.px * (1 - sl), exit: number | null = null, ex = bs[bs.length - 1], moved = false; const cur: { t: number; v: number }[] = [];
      const notional = e.size * EQ, qty = notional / e.px;
      for (const b of bs.slice(1)) {
        if (b.l <= stop) { exit = stop; ex = b; break; } if (b.h >= e.px * (1 + tp)) { exit = e.px * (1 + tp); ex = b; break; }
        if (be && !moved && b.h >= e.px * 1.01) { stop = Math.max(stop, e.px); moved = true; }
        cur.push({ t: new Date(b.t).getTime(), v: (b.c - e.px) * qty });
      }
      const fin = exit ?? bs[bs.length - 1].c; const net = (fin * (1 - SLIP) / e.px - 1);
      if (exit != null) { r.done++; cur.push({ t: new Date(ex.t).getTime(), v: (exit - e.px) * qty }); if (net > 0) r.wins++; } else r.open++;
      r.hold += (new Date(ex.t).getTime() - e.at.getTime()) / 3600e3; r.retPct += net * 100; r.pnl += net * notional; curves.push(cur);
    }
    // portfolio drawdown: sum of mark-to-market P&L of all positions over time (closed positions hold their realised P&L)
    const ts = [...new Set(curves.flat().map((p) => p.t))].sort((a, b) => a - b); let peak = 0;
    for (const t of ts) { let v = 0; for (const c of curves) { const last = [...c].reverse().find((p) => p.t <= t); if (last) v += last.v; } peak = Math.max(peak, v); r.mdd = Math.min(r.mdd, ((v - peak) / EQ) * 100); }
    return r;
  };

  const L = ["V1", "V2", "V3"]; const out: Record<string, any> = {};
  for (const l of L) {
    const f = funnel[l]; const primary = l === "V1" ? [0.06, 0.03] : [0.02, 0.01];
    out[l] = { f, sim: await simulate(f.entries, primary[0], primary[1], true), strat: {} as Record<string, Res> };
    if (l !== "V1") for (const [n, tp, sl] of EXIT_STRATEGIES) { out[l].strat[n] = await simulate(f.entries, tp, sl, false); out[l].strat[n + "+BE"] = await simulate(f.entries, tp, sl, true); }
  }
  const row = (m: string, fn: (l: string) => any) => `| ${m} | ${L.map(fn).join(" | ")} |\n`;
  let md = `# ANCHORLINE V1 vs V2 vs V3 replay\n\nDay ${DAY}; decision grid (UTC) ${GRID.map((g) => g.toISOString().slice(11, 16)).join(", ")}; generated ${new Date().toISOString()}. All versions use the same stored articles, the same AI signals and the same point-in-time 5-minute bars (SPY benchmark). **No orders were placed.** Costs: 5 bps slippage per side, commission $0.\n\n`;
  md += `| Metric | V1 | V2 | V3 |\n|---|---|---|---|\n`;
  md += row("Articles collected", () => items.length) + row("Articles reaching AI analysis (status analysed/dropped/skipped)", () => analysed) + row("News-to-analysis conversion", () => pct(analysed, items.length));
  md += row("Signals available (bullish, or net-positive mixed for V3)", (l) => out[l].f.cand);
  md += row("Analysis-to-investment conversion (pass AI minimums)", (l) => `${out[l].f.minsOk}/${out[l].f.cand} (${pct(out[l].f.minsOk, out[l].f.cand)})`);
  md += row("Investment-to-risk conversion (score >= limited band, sent to risk)", (l) => `${out[l].f.reachedRisk}/${out[l].f.minsOk} (${pct(out[l].f.reachedRisk, out[l].f.minsOk)})`);
  md += row("Risk-qualified (low/moderate)", (l) => out[l].f.riskOk);
  md += row("Watchlisted at some point", (l) => l === "V1" ? "n/a" : out[l].f.watchEver);
  md += row("Watchlist-to-buy conversion", (l) => l === "V1" ? "n/a" : `${out[l].f.watchPromoted}/${out[l].f.watchEver} (${pct(out[l].f.watchPromoted, out[l].f.watchEver)})`);
  md += row("Simulated entries (buys)", (l) => out[l].f.entries.length);
  md += row("Buy-to-completed-trade conversion (target/stop/breakeven hit so far)", (l) => `${out[l].sim.done}/${out[l].sim.n} (${pct(out[l].sim.done, out[l].sim.n)})`);
  md += row("Total completed trades", (l) => out[l].sim.done) + row("Still open at report time", (l) => out[l].sim.open);
  md += row("Average holding duration (hours; open positions to last bar)", (l) => out[l].sim.n ? (out[l].sim.hold / out[l].sim.n).toFixed(1) : "n/a");
  md += row("Net P&L after costs ($, on $100k, primary exits)", (l) => out[l].sim.n ? out[l].sim.pnl.toFixed(0) : "n/a");
  md += row("Maximum drawdown (% of $100k)", (l) => out[l].sim.n ? out[l].sim.mdd.toFixed(2) + "%" : "n/a");
  md += `\nPrimary exits: V1 +6%/-3% with breakeven at +1%; V2/V3 Strategy B (+2%/-1%) with breakeven at +1%.\n`;
  md += `\n## Exit strategies on identical entries (V2 and V3)\n\n| Version | Strategy | Entries | Completed | Open | Wins (completed) | Avg net return % | Net P&L $ | Max DD % |\n|---|---|---|---|---|---|---|---|---|\n`;
  for (const l of ["V2", "V3"]) for (const [k, r] of Object.entries(out[l].strat) as [string, Res][]) md += `| ${l} | ${k} | ${r.n} | ${r.done} | ${r.open} | ${r.wins} | ${r.n ? (r.retPct / r.n).toFixed(2) : "n/a"} | ${r.n ? r.pnl.toFixed(0) : "n/a"} | ${r.n ? r.mdd.toFixed(2) : "n/a"} |\n`;
  md += `\n## Why candidates did not convert (counts of signal-time rejections)\n\n`;
  for (const l of L) md += `- **${l}:** ${Object.entries(out[l].f.reasons).sort((a: any, b: any) => b[1] - a[1]).map(([k, n]) => `${k} (${n})`).join("; ") || "none"}\n`;
  md += `\n## Remaining bottleneck\n\nUpstream of every rubric: of ${items.length} articles only ${analysed} (${pct(analysed, items.length)}) reached AI analysis, and those produced ${funnel.V3.cand} usable bullish/net-positive signals. The binding constraint is AI analysis throughput on the free Gemini quota (about 60 calls a day, 12 articles per call), followed for V1 by its fixed 90-name list (${funnel.V1.reasons["not on 90-name list"] ?? 0} of ${funnel.V1.cand} signals rejected). Within V2/V3 the threshold changes add only ${funnel.V3.reachedRisk - funnel.V2.reachedRisk} candidate(s) to risk assessment; lowering AI minimums further is not the lever. The next lever is analysing more articles per day, not looser scores. No threshold is lowered automatically to meet the daily target.\n`;
  md += `\n## Limitations\n\n- One session (${DAY}) of stored news: sample sizes are tiny; none of the profitability numbers is statistically meaningful.\n- AI signals were produced after the decision times (look-ahead on AI timing only; each signal only uses articles published before the decision time).\n- Risk stage uses an assumed 0.10% spread and fresh quote; live trading applies the real 0.4% spread, quote-age and price checks.\n- V1's day-move >4% gate cannot be reproduced point-in-time, so V1 counts are an upper bound.\n- "Completed" means target, stop or breakeven stop hit within the data window; most positions have had less than one session.\n- Free Gemini quota limits how many articles are analysed; the same signals are used for all versions.\n- Mixed/neutral "net positive" signals only exist for articles analysed after this field was added.\n`;
  fs.writeFileSync("docs/REPLAY_V1_V2_V3.md", md); console.log(md);
  await pool().end();
})().catch((e) => { console.log("ERR", e.stack?.slice(0, 800)); process.exit(1); });
