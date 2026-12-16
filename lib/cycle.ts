import crypto from "crypto";
import { acquireLock, releaseLock, logError, q } from "./db";
import { alpaca } from "./alpaca";
import { scanNews } from "./news";
import { analyzeNew } from "./signals";
import { currentRules, listRules, saveRules } from "./rules";
import { reconcile, manageOpen, considerBuys, snapshotEquity } from "./engine";
import { pollInbox } from "./mail";
import { maybeSendReport, maybeSendTestReport } from "./report";
import { kvGet, kvSet } from "./db";
import { nyMinutes } from "./clock";

/** One 15-minute cycle. Safe to repeat or overlap (lease lock + idempotent orders). */
export async function runCycle() {
  const holder = crypto.randomUUID();
  if (!(await acquireLock("cycle", holder, 240))) return { skipped: "another run holds the lock" };
  const sum: Record<string, any> = { at: new Date().toISOString() };
  try {
    const step = async (name: string, fn: () => Promise<any>) => { try { sum[name] = await fn(); } catch (e: any) { sum[name] = { error: String(e.message).slice(0, 120) }; await logError("cycle:" + name, e); } };
    await step("inbox", pollInbox);
    let acct: any = null, positions: any[] = [], clock: any = null;
    try { [acct, positions, clock] = await Promise.all([alpaca.account(), alpaca.positions(), alpaca.clock()]); sum.broker = { equity: acct.equity, open: clock.is_open, positions: positions.length }; }
    catch (e: any) { sum.broker = { error: String(e.message).slice(0, 120) }; await logError("cycle:broker", e); }

    // news: at most once an hour, around the clock
    const last = (await kvGet<number>("last_news_scan")) ?? 0;
    if (Date.now() - last > 55 * 60 * 1000) { await kvSet("last_news_scan", Date.now()); await step("news", scanNews); }
    await step("signals", () => analyzeNew(12));

    if (acct) {
      const { version, rules } = await currentRules();
      const mins = nyMinutes();
      await step("reconcile", () => reconcile(positions));
      positions = await alpaca.positions().catch(() => positions);
      await step("manage", () => manageOpen(rules, positions, acct.equity, clock.is_open, mins));
      if (clock.is_open) { positions = await alpaca.positions().catch(() => positions); await step("buys", () => considerBuys(rules, version, positions, acct, mins)); }
      else sum.buys = { skippedWindow: "market closed" };
      // sell-everything instruction is complete once nothing is held
      if (rules.sell_all_requested && positions.length === 0 && !(await q("select 1 from pilot.trades where status in ('open','pending','closing') limit 1")).length)
        await saveRules({ ...rules, sell_all_requested: false }, "system", "Sell-everything completed; flag cleared");
      await step("snapshot", () => snapshotEquity(acct, positions));
    }
    await step("report", maybeSendReport);
    await step("testreport", maybeSendTestReport);
    await q("insert into pilot.run_log(summary) values($1)", [JSON.stringify(sum)]);
  } finally { await releaseLock("cycle", holder); }
  return sum;
}
