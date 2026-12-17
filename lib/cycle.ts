import crypto from "crypto";
import { acquireLock, releaseLock, logError, q } from "./db";
import { alpaca } from "./alpaca";
import { scanNews } from "./news";
import { analyzeNew } from "./signals";
import { currentRules, saveRules } from "./rules";
import { reconcile, manageOpen, considerBuys, snapshotEquity } from "./engine";
import { pollInbox } from "./mail";
import { maybeSendReport, maybeSendTestReport } from "./report";
import { kvGet, kvSet } from "./db";
import { nyMinutes } from "./clock";
import { activeRubric, V1, loadProfile } from "./rubric";
import { dailyTarget } from "./target";
import { buildCtx, capacity, protectionPause, runV2 } from "./v2";

/** One cycle. mode "full" (every 15 min) or "watch" (every 10 min in market hours: exits + watchlist only).
 *  Safe to repeat or overlap (lease lock + idempotent orders). */
export async function runCycle(mode: "full" | "watch" = "full") {
  const holder = crypto.randomUUID();
  if (!(await acquireLock("cycle", holder, 240))) return { skipped: "another run holds the lock" };
  const sum: Record<string, any> = { at: new Date().toISOString(), mode };
  try {
    const step = async (name: string, fn: () => Promise<any>) => { try { sum[name] = await fn(); } catch (e: any) { sum[name] = { error: String(e.message).slice(0, 120) }; await logError("cycle:" + name, e); } };
    sum.profile = await loadProfile();
    if (mode === "watch") { // reassess every 10 min; every 5 min while behind the daily purchase target (within API limits)
      const tgw = await dailyTarget().catch(() => null); const gap = (tgw?.behind_pace ? 5 : 10) * 60000 - 20000;
      const lastW = (await kvGet<number>("last_watch")) ?? 0;
      if (Date.now() - lastW < gap) { await releaseLock("cycle", holder); return { skipped: "watch interval not reached" }; }
      await kvSet("last_watch", Date.now());
    }
    if (mode === "full") await step("inbox", pollInbox);
    let acct: any = null, positions: any[] = [], clock: any = null;
    try { [acct, positions, clock] = await Promise.all([alpaca.account(), alpaca.positions(), alpaca.clock()]); sum.broker = { equity: acct.equity, open: clock.is_open, positions: positions.length }; }
    catch (e: any) { sum.broker = { error: String(e.message).slice(0, 120) }; await logError("cycle:broker", e); }

    if (mode === "full") {
      // news: at most once an hour, around the clock
      const last = (await kvGet<number>("last_news_scan")) ?? 0;
      if (Date.now() - last > 55 * 60 * 1000) { await kvSet("last_news_scan", Date.now()); await step("news", scanNews); }
      // behind the daily target -> look at more articles (discovery only; thresholds and safety rules are unchanged)
      const tg = await dailyTarget().catch(() => null); sum.target = tg ? { today: tg.today_target, actual: tg.today_actual, required: tg.required, feasibility: tg.feasibility } : null;
      await step("signals", () => analyzeNew(tg?.behind_pace ? 36 : 24));
    }

    if (acct) {
      const rubric = await activeRubric();
      sum.rubric = rubric;
      const { version, rules } = await currentRules();
      const mins = nyMinutes();
      await step("reconcile", () => reconcile(positions));
      positions = await alpaca.positions().catch(() => positions);
      await step("manage", () => manageOpen(rules, positions, acct.equity, clock.is_open, mins));
      if (clock.is_open) {
        positions = await alpaca.positions().catch(() => positions);
        const pause = await protectionPause(acct);
        if (pause) sum.protection = pause;
        if (rubric !== V1.id) {
          await step("opp_live", async () => runV2("live", await buildCtx(acct, positions, mins, true)));
        } else {
          if (mode === "full" && !pause) await step("buys", () => considerBuys(rules, version, positions, acct, mins));
          else sum.buys = { skippedWindow: pause ? "protection pause: " + pause : "watch run (V1 buys run in full cycles)" };
          // V2 runs in SHADOW alongside V1: records what it would have done, never places orders
          await step("opp_shadow", async () => runV2("shadow", await buildCtx(acct, positions, mins, true)));
        }
      } else sum.buys = { skippedWindow: "market closed" };
      // sell-everything instruction is complete once nothing is held
      if (rules.sell_all_requested && positions.length === 0 && !(await q("select 1 from pilot.trades where status in ('open','pending','closing') limit 1")).length)
        await saveRules({ ...rules, sell_all_requested: false }, "system", "Sell-everything completed; flag cleared");
      await step("snapshot", () => snapshotEquity(acct, positions));
      await step("capacity", capacity);
    }
    if (mode === "full") { await step("report", maybeSendReport); await step("testreport", maybeSendTestReport); }
    await q("insert into pilot.run_log(summary) values($1)", [JSON.stringify(sum)]);
  } finally { await releaseLock("cycle", holder); }
  return sum;
}
