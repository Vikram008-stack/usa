import crypto from "crypto";
import { alpaca, Position } from "./alpaca";
import { FIXED, SECTORS, UNIVERSE, Rules } from "./config";
import { q, q1, logError } from "./db";
import { currentRules } from "./rules";
import { linkOpens } from "./news";
import { trustOf, updateTrust, recordTrustOnClose } from "./trust";
import { exitParams } from "./rubric";
import { isLastDay, nyDate, nyMinutes, tradingDaysHeld, inPilot } from "./clock";

const OPEN_MIN = 9 * 60 + 30, CLOSE_MIN = 16 * 60;
const BUY_AFTER = OPEN_MIN + 10;        // not in the first 10 minutes
const BUY_BEFORE = CLOSE_MIN - 30;      // not in the last half hour
const FORCE_SELL_FROM = 15 * 60;        // last day: liquidate from 15:00 ET (retried every run)

const sh = (s: string) => crypto.createHash("sha1").update(s).digest("hex").slice(0, 10);

async function decide(symbol: string, action: string, accepted: boolean, reason: string, newsId?: string | null, detail: any = {}) {
  await q("insert into pilot.decisions(symbol,action,accepted,reason,news_id,detail) values($1,$2,$3,$4,$5,$6)", [symbol, action, accepted, reason, newsId ?? null, JSON.stringify(detail)]);
}
async function rejectOnce(symbol: string, newsId: string, reason: string, detail: any = {}) {
  const ex = await q1("select 1 from pilot.decisions where news_id=$1 and symbol=$2 and action='buy' and accepted=false and reason=$3", [newsId, symbol, reason]);
  if (!ex) await decide(symbol, "buy", false, reason, newsId, detail);
}

/** Fill in trades whose entry/exit orders have settled at the broker. */
export async function reconcile(positions: Position[]) {
  const posBy = new Map(positions.map((p) => [p.symbol, p]));
  const trades = await q<any>("select * from pilot.trades where status in ('pending','open','closing')");
  for (const t of trades) {
    try {
      const buy = t.buy_order_id ? await alpaca.order(t.buy_order_id) : null;
      if (t.status === "pending") {
        if (buy && buy.status === "filled") {
          await q("update pilot.trades set status='open', qty=$2, entry_price=$3 where id=$1", [t.id, +buy.filled_qty, +buy.filled_avg_price]);
        } else if (buy && ["canceled", "expired", "rejected"].includes(buy.status)) {
          await q("update pilot.trades set status='failed', closed_at=now(), exit_reason=$2 where id=$1", [t.id, "buy " + buy.status]);
        }
        continue;
      }
      if (posBy.has(t.symbol)) {
        // A submitted sell stays open until the broker confirms the full closing fill; if it died unfilled, re-arm the exit.
        if (t.status === "closing" && t.sell_order_id) { const so = await alpaca.order(t.sell_order_id); if (["canceled", "expired", "rejected"].includes(so.status)) await q("update pilot.trades set status='open', sell_order_id=null where id=$1", [t.id]); }
        continue;
      }
      // Position is gone: find how it closed.
      let exitPx: number | null = null, why = "closed at broker";
      if (t.sell_order_id) { const so = await alpaca.order(t.sell_order_id); if (so.status === "filled") { exitPx = +so.filled_avg_price; why = t.exit_reason || "sold"; } }
      if (exitPx == null && buy?.legs) {
        for (const l of buy.legs) if (l.status === "filled") { exitPx = +l.filled_avg_price; why = l.type === "stop" || l.order_type === "stop" ? "stop-loss hit (broker)" : "profit target hit (broker)"; }
      }
      if (exitPx == null) continue; // not settled yet; try again next run
      const pnl = (exitPx - +t.entry_price) * +t.qty;
      await q("update pilot.trades set status='closed', closed_at=now(), exit_price=$2, exit_reason=$3, pnl=$4 where id=$1", [t.id, exitPx, why, pnl]);
      await decide(t.symbol, "sell", true, `${why}; P&L ${pnl.toFixed(2)}`, t.news_id, { trade: t.id });
      await recordTrustOnClose(t.id).catch((e) => logError("trust:close", e));
    } catch (e) { await logError("reconcile:" + t.symbol, e); }
  }
}

async function sell(t: any, pos: Position, reason: string) {
  const cid = `al-sell-${t.id}-${sh(reason)}`;
  try {
    const o = await alpaca.sellAll(t.symbol, pos.qty, cid);
    await q("update pilot.trades set status='closing', sell_order_id=$2, exit_reason=$3 where id=$1", [t.id, o.id, reason]);
    await decide(t.symbol, "sell", true, reason, t.news_id, { trade: t.id, qty: pos.qty, px: pos.current_price });
    return true;
  } catch (e) { await logError("sell:" + t.symbol, e); return false; }
}

export async function manageOpen(rules: Rules, positions: Position[], equity: number, open: boolean, minutes: number) {
  const out = { sold: 0, ratcheted: 0 };
  const posBy = new Map(positions.map((p) => [p.symbol, p]));
  const trades = await q<any>("select * from pilot.trades where status='open'");
  for (const t of trades) {
    const pos = posBy.get(t.symbol);
    if (!pos) continue;
    try {
      const px = pos.current_price, entry = +t.entry_price;
      await q("update pilot.trades set high_water=greatest(coalesce(high_water,0),$2) where id=$1", [t.id, px]);
      if (!open) continue; // orders only during market hours; broker-side brackets protect meanwhile
      const held = await tradingDaysHeld(t.opened_at);
      const bear = await q1(
        "select s.reason from pilot.signals s join pilot.news_items n on n.id=s.news_id where s.symbol=$1 and s.direction='bearish' and s.quote_ok and s.confidence>=$2 and s.importance>=$3 and s.created_at>$4 and n.tier>0 and n.tier<=2 and n.status<>'flagged' limit 1",
        [t.symbol, rules.min_confidence, rules.min_importance, t.opened_at]);
      let why: string | null = null;
      if (rules.sell_all_requested) why = "sell-everything instruction from Karthik";
      else if (isLastDay() && minutes >= FORCE_SELL_FROM) why = "final day: all positions closed before the close";
      else if (held >= rules.max_hold_days && minutes >= OPEN_MIN + 15) why = `max hold of ${rules.max_hold_days} trading days reached`;
      else if (px <= +t.stop_price) why = `stop-loss: ${(((px / entry) - 1) * 100).toFixed(1)}% vs entry`;
      else if (px >= +t.target_price) why = `profit target: +${(((px / entry) - 1) * 100).toFixed(1)}% vs entry`;
      else if (bear) why = `adverse news: ${(bear as any).reason}`;
      else if (pos.market_value > FIXED.MAX_POSITION_PCT * equity) why = `position ${(pos.market_value / equity * 100).toFixed(1)}% of portfolio exceeds the 10% cap`;
      else if ((rules.banned_symbols.includes(t.symbol) || rules.banned_sectors.includes(SECTORS[t.symbol])) ) why = "symbol/sector banned by updated rules";
      if (why) { if (await sell(t, pos, why)) out.sold++; continue; }
      // breakeven ratchet once clearly in profit
      if (px >= entry * (1 + exitParams(t.rubric === "V1" || !t.rubric ? "ANCHORLINE_V1" : "ANCHORLINE_V3_LENIENT").breakeven_at) && +t.stop_price < entry) {
        const b = await alpaca.order(t.buy_order_id);
        const stopLeg = (b.legs ?? []).find((l: any) => (l.order_type || l.type) === "stop" && ["new", "accepted", "held", "pending_new"].includes(l.status));
        if (stopLeg) {
          const ns = Math.round(entry * 1.001 * 100) / 100;
          await alpaca.replaceStop(stopLeg.id, ns);
          await q("update pilot.trades set stop_price=$2 where id=$1", [t.id, ns]);
          await decide(t.symbol, "ratchet", true, `stop raised to breakeven ${ns}`, t.news_id, { trade: t.id });
          out.ratcheted++;
        }
      }
    } catch (e) { await logError("manage:" + t.symbol, e); }
  }
  return out;
}

export function sizePct(rules: Rules, conf: number, tier: number, trust: number) {
  const confF = Math.min(1, Math.max(0.6, 0.6 + 0.4 * ((conf - rules.min_confidence) / Math.max(0.01, 1 - rules.min_confidence))));
  const srcF = tier === 1 ? 1 : tier === 2 ? 0.95 : 0.75;
  const trustF = 0.85 + 0.3 * trust;
  return Math.min(FIXED.MAX_POSITION_PCT, rules.position_pct * confF * srcF * trustF);
}

export async function considerBuys(rules: Rules, version: number, positions: Position[], acct: { equity: number; cash: number }, minutes: number) {
  const out = { considered: 0, bought: 0, rejected: 0, skippedWindow: "" };
  const today = nyDate();
  if (!inPilot(today)) { out.skippedWindow = "outside pilot dates"; return out; }
  if (rules.paused) { out.skippedWindow = "paused by Karthik"; return out; }
  if (isLastDay(today)) { out.skippedWindow = "final day: no new buys"; return out; }
  if (minutes < BUY_AFTER || minutes > BUY_BEFORE) { out.skippedWindow = "outside buy window"; return out; }

  const cands = await q<any>(
    `select s.*, n.publisher, n.tier, n.url, n.title, n.published_at, n.id nid
     from pilot.signals s join pilot.news_items n on n.id=s.news_id
     where s.quote_ok and s.direction='bullish' and n.published_at > now() - interval '${FIXED.V1_MAX_AGE_HOURS} hours'
       and not exists (select 1 from pilot.decisions d where d.news_id=s.news_id and d.symbol=s.symbol and d.action='buy')
     order by s.created_at desc limit 40`);
  const ranked: any[] = [];
  for (const c of cands) { const tr = await trustOf(c.publisher); ranked.push({ ...c, trust: tr.score, blocked: tr.blocked, rank: c.importance * c.confidence * (c.tier === 1 ? 1.1 : c.tier === 2 ? 1 : 0.8) * (0.5 + tr.score) }); }
  ranked.sort((a, b) => b.rank - a.rank);

  const heldSyms = new Set(positions.map((p) => p.symbol));
  let openTrades = +(await q1<any>("select count(*) n from pilot.trades where status in ('pending','open','closing')"))!.n;
  const todays = +(await q1<any>("select count(*) n from pilot.trades where opened_at::date = (now() at time zone 'America/New_York')::date and status<>'failed'"))!.n;
  let newToday = todays;
  let cash = acct.cash;

  for (const c of ranked) {
    out.considered++;
    const sym = c.symbol;
    const rej = async (why: string, d: any = {}) => { out.rejected++; await rejectOnce(sym, c.nid, why, d); };
    try {
      if (!UNIVERSE.includes(sym)) { await rej("not on approved liquid list"); continue; }
      if (rules.banned_symbols.includes(sym) || rules.banned_sectors.includes(SECTORS[sym])) { await rej("symbol or sector banned by rules v" + version); continue; }
      if (c.blocked) { await rej(`publisher ${c.publisher} blocked after poor record`); continue; }
      if (c.tier === 0) { await rej("publisher not trusted"); continue; }
      if (c.confidence < rules.min_confidence) { await rej(`confidence ${c.confidence.toFixed(2)} below ${rules.min_confidence}`); continue; }
      if (c.importance < rules.min_importance) { await rej(`importance ${c.importance}/10 below ${rules.min_importance}`); continue; }
      if (heldSyms.has(sym)) { await rej("already held"); continue; }
      if (newToday >= rules.max_new_trades_per_day) { await rej("daily new-trade limit reached"); continue; }
      if (openTrades >= rules.max_open_positions) { await rej("max open positions reached"); continue; }
      if (c.tier === 3) {
        const corr = await q1("select 1 from pilot.signals s2 join pilot.news_items n2 on n2.id=s2.news_id where s2.symbol=$1 and s2.direction='bullish' and s2.quote_ok and n2.tier in (1,2) and n2.published_at between $2::timestamptz - interval '24 hours' and $2::timestamptz + interval '24 hours' limit 1", [sym, c.published_at]);
        if (!corr) { await rej("Tier-3 source without a second, more reliable outlet confirming within 24h"); continue; }
      }
      const link = await linkOpens(c.url, c.tier);
      await q("update pilot.news_items set link_ok=$2 where id=$1", [c.nid, link]);
      if (!link) { await rej("news link does not open"); continue; }

      const asset = await alpaca.asset(sym);
      if (!asset || !asset.tradable || asset.status !== "active") { await rej("asset not tradable"); continue; }
      const qt = await alpaca.quote(sym);
      const mid = (qt.bid + qt.ask) / 2;
      const ageQ = (Date.now() - new Date(qt.quoteTs).getTime()) / 1000;
      if (!(qt.bid > 0 && qt.ask > 0 && qt.ask >= qt.bid)) { await rej("price data not believable (bad quote)"); continue; }
      if (ageQ > 180) { await rej(`price data stale (${Math.round(ageQ)}s old)`); continue; }
      if (Math.abs(qt.last - mid) / mid > 0.015) { await rej("price data inconsistent (last trade vs quote)"); continue; }
      const spread = ((qt.ask - qt.bid) / mid) * 100;
      if (spread > rules.max_spread_pct) { await rej(`spread ${spread.toFixed(2)}% too wide`); continue; }
      if (mid < FIXED.MIN_PRICE) { await rej("price below $5"); continue; }
      const snap = await alpaca.snapshot(sym);
      const prev = snap?.prevDailyBar?.c;
      if (prev) {
        const mv = ((mid - prev) / prev) * 100;
        if (Math.abs(mv) > 25) { await rej(`price data suspicious: ${mv.toFixed(1)}% jump`); continue; }
        if (mv > rules.max_day_move_pct) { await rej(`already up ${mv.toFixed(1)}% today; news likely priced in`); continue; }
      }

      // sizing, always inside the fixed rules
      const pct = sizePct(rules, c.confidence, c.tier, c.trust);
      const reserve = Math.max(rules.cash_buffer_pct, FIXED.MIN_CASH_BUFFER_PCT) * acct.equity;
      const spendable = Math.max(0, cash - reserve);
      const notional = Math.min(pct * acct.equity, spendable, FIXED.MAX_POSITION_PCT * acct.equity);
      const price = qt.ask;
      const qty = Math.floor(notional / price);
      if (qty < 1) { await rej("insufficient spendable cash after 5% buffer"); continue; }
      if ((qty * price) / acct.equity > FIXED.MAX_POSITION_PCT) { await rej("would exceed 10% cap"); continue; }

      const stop = Math.round(price * (1 - rules.stop_pct) * 100) / 100;
      const target = Math.round(price * (1 + rules.target_pct) * 100) / 100;
      const cid = `al-buy-${sym}-${sh(c.nid)}`;
      const memo =
        `THESIS: ${c.reason}\nNEWS: "${c.title}" — ${c.publisher} (Tier ${c.tier}), ${c.url}\n` +
        `SIGNAL: bullish, confidence ${c.confidence.toFixed(2)}, importance ${c.importance}/10; publisher trust ${c.trust.toFixed(2)}\n` +
        `SIZE: ${qty} sh ≈ $${(qty * price).toFixed(0)} (${((qty * price) / acct.equity * 100).toFixed(1)}% of portfolio; cap 10%)\n` +
        `RISK/REWARD: stop ${stop} (-${(rules.stop_pct * 100).toFixed(0)}%), target ${target} (+${(rules.target_pct * 100).toFixed(0)}%) = 1:${(rules.target_pct / rules.stop_pct).toFixed(1)}\n` +
        `EXIT PLAN: broker-side stop/target; stop to breakeven at +1.5%; sell on adverse news; max ${rules.max_hold_days} trading days; all sold by the final-day close.`;
      const trade = await q1<any>(
        `insert into pilot.trades(symbol,status,news_id,publisher,news_url,reason,memo,qty,entry_price,stop_price,target_price,rules_version)
         values($1,'pending',$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) returning id`,
        [sym, c.nid, c.publisher, c.url, c.reason, memo, qty, price, stop, target, version]);
      let o: any;
      try { o = await alpaca.buyBracket(sym, qty, stop, target, cid); }
      catch (e: any) { await q("update pilot.trades set status='failed', exit_reason=$2 where id=$1", [trade.id, String(e.message).slice(0, 200)]); await rej("broker rejected order: " + String(e.message).slice(0, 120)); continue; }
      await q("update pilot.trades set buy_order_id=$2 where id=$1", [trade.id, o.id]);
      await decide(sym, "buy", true, `BUY ${qty} @~${price}: ${c.reason}`, c.nid, { trade: trade.id, qty, stop, target, pct });
      out.bought++; newToday++; openTrades++; cash -= qty * price; heldSyms.add(sym);
    } catch (e) { await logError("buy:" + sym, e); }
  }
  return out;
}

export async function snapshotEquity(acct: { equity: number; cash: number }, positions: Position[]) {
  await q("insert into pilot.equity_snapshots(equity,cash,positions) values($1,$2,$3)", [acct.equity, acct.cash, JSON.stringify(positions)]);
  const px: Record<string, number> = {};
  for (const p of positions) px[p.symbol] = p.current_price;
  await updateTrust(px);
}
export { currentRules, OPEN_MIN };
