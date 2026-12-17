// ANCHORLINE_V2_OPPORTUNITY decision engine. AI proposes (signals); everything here is deterministic code.
import crypto from "crypto";
import { alpaca, Position } from "./alpaca";
import { FIXED, SECTORS } from "./config";
import { q, q1, logError } from "./db";
import { V2, profile } from "./rubric";
import { allocation, band, firstTradable, freshnessScore, marketScore, MarketInputs, needsConfirmation, opportunityScore, rankScore, riskClass, riskScore, sourceScore } from "./score";
import { verifySymbol } from "./universe";
import { trustOf } from "./trust";
import { isLastDay, nyDate, nyMinutes, inPilot, tradingDays } from "./clock";

const sh = (s: string) => crypto.createHash("sha1").update(s).digest("hex").slice(0, 10);
const sd = (a: number[]) => { if (a.length < 3) return 0; const m = a.reduce((x, y) => x + y, 0) / a.length; return Math.sqrt(a.reduce((x, y) => x + (y - m) ** 2, 0) / (a.length - 1)); };
const nyMin = (iso: string) => nyMinutes(new Date(iso));
const inRth = (iso: string) => { const m = nyMin(iso); return m >= 570 && m < 960; };

/** Daily-loss / drawdown protection. Returns a reason when new buys must pause. */
export async function protectionPause(acct: { equity: number; last_equity?: number }): Promise<string | null> {
  if (acct.last_equity && acct.last_equity > 0) {
    const d = ((acct.equity - acct.last_equity) / acct.last_equity) * 100;
    if (d <= -V2.caps.daily_loss_pct) return `daily loss ${d.toFixed(2)}% breached the ${V2.caps.daily_loss_pct}% limit`;
  }
  const peak = await q1<{ p: string }>("select max(equity) p from pilot.equity_snapshots");
  const hi = Math.max(+(peak?.p ?? 0), 100000);
  const dd = ((acct.equity - hi) / hi) * 100;
  if (dd <= -V2.caps.drawdown_pct) return `drawdown ${dd.toFixed(2)}% from peak breached the ${V2.caps.drawdown_pct}% limit`;
  return null;
}

/** Point-in-time market confirmation inputs (only data available now). Returns null when valid data is not available. */
export async function marketInputs(sym: string, effStart: Date, asOf: Date = new Date()): Promise<(MarketInputs & { detail: any }) | null> {
  const now = asOf; // point-in-time: only bars up to asOf are used
  if (!inRth(now.toISOString())) return null;
  const start = new Date(now.getTime() - 9 * 864e5).toISOString();
  const [bs, bb] = await Promise.all([alpaca.barsRange(sym, "5Min", start, now.toISOString(), "iex", 1000), alpaca.barsRange("SPY", "5Min", start, now.toISOString(), "iex", 1000)]);
  const day = nyDate(now);
  const rth = (b: any[]) => b.filter((x) => inRth(x.t));
  const split = (b: any[]) => { const t = rth(b).filter((x) => nyDate(new Date(x.t)) === day); const p = rth(b).filter((x) => nyDate(new Date(x.t)) !== day); return { t, p }; };
  const S = split(bs), B = split(bb);
  if (S.t.length < 3 || B.t.length < 3) return null;
  const from = Math.max(effStart.getTime(), new Date(S.t[0].t).getTime());
  const aft = (a: any[]) => a.filter((x) => new Date(x.t).getTime() >= from);
  const sA = aft(S.t), bA = aft(B.t);
  if (sA.length < 3 || bA.length < 3) return null;
  const ret = (a: any[]) => ((a[a.length - 1].c / a[0].o) - 1) * 100;
  const stockRet = ret(sA), benchRet = ret(bA);
  // relative volume: today's cumulative volume over the first K bars vs the average of the same K bars in prior sessions
  const K = S.t.length; const bySess = new Map<string, any[]>();
  for (const x of S.p) { const d = nyDate(new Date(x.t)); (bySess.get(d) ?? bySess.set(d, []).get(d)!).push(x); }
  const priors = [...bySess.values()].filter((a) => a.length >= K).slice(-5).map((a) => a.slice(0, K).reduce((s, x) => s + x.v, 0));
  if (priors.length < 2) return null;
  const todayV = S.t.reduce((s, x) => s + x.v, 0), avgPrior = priors.reduce((a, b) => a + b, 0) / priors.length;
  if (avgPrior <= 0) return null;
  const relVol = todayV / avgPrior;
  const recent = S.t.slice(-13); const rets: number[] = [];
  for (let i = 1; i < recent.length; i++) rets.push(Math.log(recent[i].c / recent[i - 1].c) * 100);
  const sigma5m = sd(rets);
  return { stockRet, benchRet, relVol, sigma5m, detail: { stockRet, benchRet, relVol, sigma5m, bars: S.t.length, priorSessions: priors.length } };
}

type Ctx = { acct: { equity: number; cash: number; last_equity?: number }; positions: Position[]; open: boolean; minutes: number; pending: number; newToday: number; finalEntries: number; paused: string | null; spyDay: number };

async function dailyVol(sym: string) {
  const bars: any[] = await alpaca.barsRange(sym, "1Day", new Date(Date.now() - 45 * 864e5).toISOString(), new Date(Date.now() - 20 * 60000).toISOString(), "sip", 40);
  const r: number[] = []; for (let i = 1; i < bars.length; i++) r.push(((bars[i].c / bars[i - 1].c) - 1) * 100);
  return sd(r.slice(-20));
}

async function upsert(c: any, f: Record<string, any>) {
  const ex = await q1<any>("select id, original_score from pilot.v2_candidates where news_id=$1 and symbol=$2 and rubric=$3", [c.news_id, c.symbol, profile.label]);
  const next = new Date(Date.now() + V2.watch.reassess_minutes * 60000);
  const exp = new Date(new Date(c.published_at).getTime() + V2.watch.expire_hours * 3600e3);
  if (!ex) await q("insert into pilot.v2_candidates(news_id,symbol,stage,score,components,risk,risk_detail,original_score,missing,required,size_pct,reason,mode,next_eval,expires_at,rubric) values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)",
    [c.news_id, c.symbol, f.stage, f.score ?? null, JSON.stringify(f.components ?? null), f.risk ?? null, JSON.stringify(f.risk_detail ?? null), f.score ?? null, f.missing ?? null, f.required ?? null, f.size_pct ?? null, f.reason ?? null, f.mode, next, exp, profile.label]);
  else await q("update pilot.v2_candidates set stage=$3,score=$4,components=$5,risk=$6,risk_detail=$7,missing=$8,required=$9,size_pct=$10,reason=$11,mode=$12,last_eval=now(),next_eval=$13,original_score=coalesce(original_score,$14) where id=$1 and news_id=$2",
    [ex.id, c.news_id, f.stage, f.score ?? null, JSON.stringify(f.components ?? null), f.risk ?? null, JSON.stringify(f.risk_detail ?? null), f.missing ?? null, f.required ?? null, f.size_pct ?? null, f.reason ?? null, f.mode, next, f.score ?? null]);
}

/** Evaluate every live V2 candidate. mode 'shadow' records what V2 would do; 'live' also places orders. */
export async function runV2(mode: "shadow" | "live", ctx: Ctx) {
  const out = { evaluated: 0, bought: 0, shadow_buy: 0, watch: 0, skipped: 0, expired: 0, waiting_data: 0 };
  // one position per symbol: broker positions AND any open/pending/closing trade (orders not yet visible as positions)
  const held = new Set(ctx.positions.map((p) => p.symbol));
  for (const r of await q<any>("select symbol from pilot.trades where status in ('open','pending','closing')")) held.add(r.symbol);
  const taken = new Set<string>();
  const cands = await q<any>(
    `select s.*, n.publisher, n.url, n.evidence_url, n.title, n.published_at, n.id news_id, s.id sid, c.stage prev_stage, c.last_eval
       from pilot.signals s join pilot.news_items n on n.id=s.news_id
       left join pilot.v2_candidates c on c.news_id=s.news_id and c.symbol=s.symbol and c.rubric='${profile.label}'
      where s.quote_ok and (s.direction='bullish' or ('${V2.allow_mixed}'='true' and s.direction in ('mixed','neutral') and (s.detail->>'net_positive')='true')) and n.published_at > now() - interval '${V2.max_age_hours + 24} hours'
        and (c.id is null or c.stage in ('watch','waiting_data','ready','shadow_buy')
             or (c.stage='skipped' and exists (select 1 from pilot.signals s2 where s2.symbol=s.symbol and s2.created_at > c.last_eval and s2.id<>s.id)))
        and (c.id is null or c.mode<>'live' or c.stage<>'bought')
      order by s.created_at desc limit 60`);
  const ready: any[] = [];
  const sectorExp = (sym: string) => { const sec = SECTORS[sym] ?? `sym:${sym}`; const mv = ctx.positions.filter((p) => (SECTORS[p.symbol] ?? `sym:${p.symbol}`) === sec).reduce((s, p) => s + p.market_value, 0); return (mv / ctx.acct.equity) * 100; };
  const gross = (ctx.positions.reduce((s, p) => s + p.market_value, 0) / ctx.acct.equity) * 100;

  for (const c of cands) {
    out.evaluated++;
    const det = c.detail ?? {};
    const sym = c.symbol; const f = (stage: string, extra: any = {}) => upsert(c, { stage, mode, ...extra });
    try {
      if (held.has(sym)) { await f("skipped", { reason: "already held" }); out.skipped++; continue; }
      const eff = firstTradable(new Date(c.published_at));
      const ageMin = (Date.now() - eff.getTime()) / 60000;
      const fresh = freshnessScore(ageMin);
      if (fresh === 0) { await f("expired", { reason: `news expired (${(ageMin / 60).toFixed(1)}h since first tradable moment)` }); out.expired++; continue; }
      // company-specific bearish signal after this one invalidates the thesis
      const bearish = await q1("select 1 from pilot.signals s join pilot.news_items n on n.id=s.news_id where s.symbol=$1 and s.direction='bearish' and s.quote_ok and s.created_at > $2 limit 1", [sym, c.created_at]);
      if (bearish) { await f("expired", { reason: "thesis invalidated by later adverse news" }); out.expired++; continue; }
      const relevance = +(det.relevance ?? 0), conf = +c.confidence, imp = +c.importance;
      if (relevance < V2.min_relevance) { await f("skipped", { reason: `company relevance ${relevance} < ${V2.min_relevance}` }); out.skipped++; continue; }
      if (conf < V2.min_confidence) { await f("skipped", { reason: `AI confidence ${conf.toFixed(2)} < ${V2.min_confidence}` }); out.skipped++; continue; }
      if (imp < V2.min_importance) { await f("skipped", { reason: `financial importance ${imp}/10 < ${V2.min_importance}` }); out.skipped++; continue; }
      if (!c.thesis_ok && !String(c.reason ?? "").trim()) { await f("skipped", { reason: "no documented thesis" }); out.skipped++; continue; }
      const src = Math.max(sourceScore(c.url), c.evidence_url ? sourceScore(c.evidence_url) : 0);
      if (src === 0) { await f("skipped", { reason: "source not verified" }); out.skipped++; continue; }
      if (needsConfirmation(src)) {
        const conf2 = await q1("select 1 from pilot.signals s2 join pilot.news_items n2 on n2.id=s2.news_id where s2.symbol=$1 and s2.direction='bullish' and s2.quote_ok and s2.id<>$2 and n2.id<>$3 and n2.published_at between $4::timestamptz - interval '24 hours' and $4::timestamptz + interval '24 hours' and (n2.url ~ '(sec\\.gov|prnewswire|businesswire|globenewswire|accesswire|reuters|apnews|bloomberg|wsj|cnbc|ft\\.com|barrons|marketwatch|nytimes|fda\\.gov)') limit 1", [sym, c.sid, c.news_id, c.published_at]);
        if (!conf2) { await f("watch", { missing: "independent confirmation of the same event", required: "a second, more reliable outlet (score > 50) reporting the event within 24h", reason: `aggregator source (${src})` }); out.watch++; continue; }
      }
      const ver = await verifySymbol(sym);
      if (!ver.eligible) { await f("skipped", { reason: `ineligible security: ${ver.reason}` }); out.skipped++; continue; }

      const mi = await marketInputs(sym, eff);
      if (!mi) { await f("waiting_data", { missing: "valid intraday market data (session closed or too few bars)", required: "regular-session 5-minute bars for the stock and SPY since the news", reason: "no artificial score assigned" }); out.waiting_data++; continue; }
      const mk = marketScore(mi);
      const comps = { importance: imp * 10, source: src, confidence: conf * 100, relevance, market: mk.score, freshness: fresh };
      const score = opportunityScore(comps);
      const b = band(score);
      const compOut = { ...comps, market_detail: { relperf: mk.relperf, relvol: mk.relvol, stability: mk.stability, ...mi.detail }, band: b, event: det.category + "/" + (det.subtype ?? "") };
      if (b === "skip") { await f("skipped", { score, components: compOut, reason: `opportunity score ${score.toFixed(1)} < ${V2.bands.watch}` }); out.skipped++; continue; }
      if (b === "watch") {
        const need = (V2.watch.promote_score - (score - V2.weights.market * comps.market)) / V2.weights.market;
        await f("watch", { score, components: compOut, missing: `score ${score.toFixed(1)} < ${V2.watch.promote_score}`, required: `market confirmation score >= ${Math.min(100, need).toFixed(0)} (now ${comps.market.toFixed(0)}) with the original event still valid` }); out.watch++; continue;
      }

      // ---- risk + hard checks (live market data, freshness requirements) ----
      const qt = await alpaca.quote(sym);
      const mid = (qt.bid + qt.ask) / 2; const spreadPct = ((qt.ask - qt.bid) / mid) * 100;
      const quoteAge = (Date.now() - new Date(qt.quoteTs).getTime()) / 1000;
      const snap = await alpaca.snapshot(sym); const prev = snap?.prevDailyBar?.c; const jump = prev ? Math.abs(((mid - prev) / prev) * 100) : 0;
      const dv = await dailyVol(sym);
      const rk = riskScore({ dailyVolPct: dv, spreadPct, advUsd: ver.adv ?? 1e6, category: det.category ?? "G", confidence: conf, spyDayPct: ctx.spyDay, sectorExposurePct: sectorExp(sym), grossExposurePct: gross, quoteAgeS: quoteAge, minutesToClose: 960 - ctx.minutes, jumpPct: jump });
      const rc = riskClass(rk.score); const al = allocation(b, rc);
      const base = { score, components: compOut, risk: rk.score, risk_detail: { ...rk, class: rc, spreadPct, quoteAge, dailyVol: dv } };
      if (al === "reject") { await f("skipped", { ...base, reason: `risk ${rk.score.toFixed(0)} (${rc}) rejected` }); out.skipped++; continue; }
      if (al === "watch") { await f("watch", { ...base, missing: `risk ${rk.score.toFixed(0)} (${rc})`, required: `risk score <= ${V2.risk_bands.moderate}` }); out.watch++; continue; }
      const hard: string[] = [];
      if (mid <= V2.caps.min_price) hard.push("price <= $5");
      if (spreadPct > V2.caps.max_spread_pct) hard.push(`spread ${spreadPct.toFixed(2)}% > ${V2.caps.max_spread_pct}%`);
      if (quoteAge > V2.caps.max_quote_age_s) hard.push(`quote ${Math.round(quoteAge)}s old`);
      if (!(qt.bid > 0 && qt.ask >= qt.bid) || Math.abs(qt.last - mid) / mid > 0.015) hard.push("price data inconsistent");
      if (jump > 25) hard.push("abnormal price jump");
      if (sectorExp(sym) >= V2.caps.per_sector * 100) hard.push("sector exposure at 25% cap");
      if (hard.length) { await f("watch", { ...base, missing: hard.join("; "), required: "all hard checks pass", reason: "re-evaluated every 10 minutes" }); out.watch++; continue; }
      const trust = await trustOf(c.publisher);
      ready.push({ c, sym, base, b, al: al as number, rc, qt, rank: rankScore(score, rk.score, trust.score), score, rk });
    } catch (e) { await logError("v2:" + sym, e); }
  }

  ready.sort((a, b) => b.rank - a.rank);
  let positions = ctx.positions.length + ctx.pending, newToday = ctx.newToday, cash = ctx.acct.cash, finalE = ctx.finalEntries;
  const final = isLastDay();
  for (const r of ready) {
    const { c, sym } = r;
    const fl = (stage: string, extra: any = {}) => upsert(c, { ...r.base, stage, mode, ...extra });
    let blocked: string | null = null;
    if (taken.has(sym) || held.has(sym)) { await fl("skipped", { reason: "symbol already bought this run or held (one position per symbol)" }); continue; }
    if (ctx.paused) blocked = "protection pause: " + ctx.paused;
    else if (!inPilot()) blocked = "outside pilot dates";
    else if (positions >= V2.caps.max_positions) blocked = "10 positions open";
    else if (newToday >= V2.caps.max_new_per_day) blocked = "8 new trades today";
    else if (final && (ctx.minutes > V2.caps.final_day_last_entry_et_min || finalE >= V2.caps.max_final_day_entries)) blocked = "final-day entry limit/time";
    else if (ctx.minutes < 580 || ctx.minutes > 930) blocked = "outside entry window (09:40-15:30 ET)";
    if (blocked) { await fl("ready", { missing: blocked, required: "capacity/time window", size_pct: r.al }); continue; }
    const reserve = V2.caps.cash_buffer * ctx.acct.equity;
    const notional = Math.min(r.al * ctx.acct.equity, V2.caps.per_company * ctx.acct.equity, Math.max(0, cash - reserve));
    const price = r.qt.ask; const qty = Math.floor(notional / price);
    if (qty < 1) { await fl("skipped", { reason: "insufficient spendable cash" }); continue; }
    if ((qty * price) / ctx.acct.equity > V2.caps.per_company) { await fl("skipped", { reason: "would exceed 10% cap" }); continue; }
    if (mode === "shadow") { await fl("shadow_buy", { size_pct: (qty * price) / ctx.acct.equity, reason: `would buy ${qty} sh @~${price}` }); out.shadow_buy++; continue; }
    // live execution (same broker protections as V1: idempotent bracket order)
    const stop = Math.round(price * (1 - V2.exits.stop) * 100) / 100, target = Math.round(price * (1 + V2.exits.target) * 100) / 100;
    const cid = `al2-buy-${sym}-${sh(c.news_id)}`;
    const mk = r.base.components.market_detail;
    const memo = `PROFILE: ${profile.name}\nTHESIS: ${c.reason}\nNEWS: "${c.title}" — ${c.publisher}, ${c.evidence_url ?? c.url}\nRUBRIC: ${V2.id} (${profile.label}) — opportunity ${r.score.toFixed(1)} (${r.b}), risk ${r.rk.score.toFixed(0)} (${r.rc}), allocation ${(r.al * 100).toFixed(1)}%\n` +
      `COMPONENTS: importance ${r.base.components.importance}, source ${r.base.components.source}, confidence ${r.base.components.confidence.toFixed(0)}, relevance ${r.base.components.relevance}, market ${r.base.components.market.toFixed(0)} (rel perf ${mk.relperf.toFixed(0)}, rel vol ${mk.relvol.toFixed(0)}, stability ${mk.stability.toFixed(0)}), freshness ${r.base.components.freshness}\n` +
      `SIZE: ${qty} sh ≈ $${(qty * price).toFixed(0)} (${((qty * price) / ctx.acct.equity * 100).toFixed(1)}%; cap 10%)\nEXIT PLAN: broker stop ${stop} (-${(V2.exits.stop * 100).toFixed(1)}%), target ${target} (+${(V2.exits.target * 100).toFixed(1)}%), breakeven at +${(V2.exits.breakeven_at * 100).toFixed(1)}%, adverse news / thesis invalidation, max 3 trading days, final liquidation.`;
    const t = await q1<any>(`insert into pilot.trades(symbol,status,news_id,publisher,news_url,reason,memo,qty,entry_price,stop_price,target_price,rules_version,rubric,score) values($1,'pending',$2,$3,$4,$5,$6,$7,$8,$9,$10,0,$11,$12) returning id`,
      [sym, c.news_id, c.publisher, c.evidence_url ?? c.url, c.reason, memo, qty, price, stop, target, profile.label, r.score]);
    try {
      const o = await alpaca.buyBracket(sym, qty, stop, target, cid);
      await q("update pilot.trades set buy_order_id=$2 where id=$1", [t.id, o.id]);
      await q("insert into pilot.decisions(symbol,action,accepted,reason,news_id,detail) values($1,'buy',true,$2,$3,$4)", [sym, `${profile.label} BUY ${qty} @~${price} (score ${r.score.toFixed(1)}, risk ${r.rk.score.toFixed(0)}): ${c.reason}`, c.news_id, JSON.stringify({ trade: t.id, rubric: profile.label })]);
      await fl("bought", { size_pct: (qty * price) / ctx.acct.equity, reason: `trade #${t.id}` });
      taken.add(sym); out.bought++; positions++; newToday++; cash -= qty * price; if (final) finalE++;
    } catch (e: any) { await q("update pilot.trades set status='failed', exit_reason=$2 where id=$1", [t.id, String(e.message).slice(0, 200)]); await fl("skipped", { reason: "broker rejected: " + String(e.message).slice(0, 100) }); }
  }
  return out;
}

export async function buildCtx(acct: any, positions: Position[], minutes: number, open: boolean): Promise<Ctx> {
  const today = (await q1<any>("select count(*) n, count(*) filter (where (opened_at at time zone 'America/New_York')::time >= '00:00') f from pilot.trades where status<>'failed' and (opened_at at time zone 'America/New_York')::date = (now() at time zone 'America/New_York')::date"));
  const pending = +(await q1<any>("select count(*) n from pilot.trades where status='pending'"))!.n;
  let spyDay = 0; try { const s = await alpaca.snapshot("SPY"); spyDay = ((s.dailyBar.c / s.prevDailyBar.c) - 1) * 100; } catch {}
  return { acct, positions, open, minutes, pending, newToday: +today.n, finalEntries: isLastDay() ? +today.n : 0, paused: await protectionPause(acct), spyDay };
}

/** Capacity monitor only: never relaxes safety or manufactures trades. */
export async function capacity() {
  const { dailyTarget } = await import("./target"); const t = await dailyTarget();
  return { profile: (await import("./rubric")).profile.name, completed: t.completed, open: t.open, pending: t.pending, required: t.required, today_target: t.today_target, today_actual: t.today_actual, sessions_left: t.sessions_left, feasibility: t.feasibility, note: "planning only - no purchase is forced" };
}
async function capacityOld() {
  const done = +(await q1<any>("select count(*) n from pilot.trades where status='closed'"))!.n;
  const last = FIXED.LAST_DAY ?? nyDate();
  let days: string[] = []; try { days = await tradingDays(nyDate(), last); } catch {}
  const remaining = Math.max(0, 20 - done);
  return { completed: done, remaining_objective: remaining, sessions_left: days.length, avg_required_per_session: days.length ? +(remaining / days.length).toFixed(2) : null, note: "monitoring only" };
}
