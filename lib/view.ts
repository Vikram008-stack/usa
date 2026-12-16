import { alpaca } from "./alpaca";
import { q, q1 } from "./db";
export const usd = (n: number) => (n < 0 ? "-$" : "$") + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const pct = (n: number) => (n >= 0 ? "+" : "") + n.toFixed(2) + "%";
export const cls = (n: number) => (n >= 0 ? "up" : "dn");
export const fmtT = (d: any) => d ? new Date(d).toLocaleString("en-GB", { timeZone: "America/New_York", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) + " ET" : "";
export const START = 100000;

export async function portfolio() {
  let acct = { equity: START, cash: START }, positions: any[] = [], ok = true;
  try { [acct as any, positions] = await Promise.all([alpaca.account(), alpaca.positions()]); } catch { ok = false; }
  const trades = await q<any>("select * from pilot.trades where status<>'failed' order by opened_at desc");
  const closed = trades.filter((t) => t.status === "closed");
  const live = new Map(positions.map((p: any) => [p.symbol, p]));
  const openT = trades.filter((t) => ["open", "pending", "closing"].includes(t.status)).map((t) => ({ ...t, live: live.get(t.symbol) }));
  const withPnl = closed.map((t) => ({ ...t, ret: ((+t.exit_price - +t.entry_price) / +t.entry_price) * 100 }));
  const best = withPnl.slice().sort((a, b) => +b.pnl - +a.pnl)[0] ?? null;
  const worst = withPnl.slice().sort((a, b) => +a.pnl - +b.pnl)[0] ?? null;
  const snaps = await q<any>("select ts, equity from pilot.equity_snapshots order by ts");
  return { acct: acct as { equity: number; cash: number }, positions, trades, closed: withPnl, openT, best, worst, snaps, ok, total: (acct as any).equity - START };
}
export function EquityLine({ snaps, scale = 1 }: { snaps: any[]; scale?: number }) { return null; }
