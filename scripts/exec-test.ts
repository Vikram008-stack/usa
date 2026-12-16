// ISOLATED paper execution test: 1 share of AAPL, buy then sell. Not a strategy trade: it never touches pilot.trades,
// publisher trust or the completed-trade count; it is recorded only in pilot.exec_tests.
import { alpaca } from "../lib/alpaca";
import { q, q1, pool } from "../lib/db";
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const SYM = "AAPL", DAY = new Date().toISOString().slice(0, 10).replace(/-/g, "");
async function waitFill(id: string, label: string) {
  for (let i = 0; i < 40; i++) {
    const o = await alpaca.order(id);
    if (o.status === "filled") return o;
    if (["canceled", "expired", "rejected"].includes(o.status)) throw new Error(`${label} order ${o.status}`);
    await sleep(3000);
  }
  throw new Error(`${label} not filled within 120s`);
}
async function rec(side: string, o: any, note: string) {
  await q("insert into pilot.exec_tests(symbol,side,qty,order_id,client_order_id,status,fill_price,filled_at,submitted_at,note) values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
    [SYM, side, o.qty, o.id, o.client_order_id, o.status, o.filled_avg_price, o.filled_at, o.submitted_at, note]);
}
(async () => {
  const key = process.env.ALPACA_API_KEY ?? "";
  const raw = await fetch("https://paper-api.alpaca.markets/v2/account", { headers: { "APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": process.env.ALPACA_SECRET_KEY! } }).then((r) => r.json());
  console.log("PAPER CHECK:", { endpoint: "paper-api.alpaca.markets", key_prefix: key.slice(0, 2), account_number: raw.account_number, status: raw.status, trading_blocked: raw.trading_blocked });
  if (!key.startsWith("PK") || !String(raw.account_number).startsWith("PA")) throw new Error("not a paper account, aborting");
  for (let i = 0; i < 40; i++) { const c = await alpaca.clock(); if (c.is_open) break; if (i === 39) throw new Error("market closed, aborting"); await sleep(20000); }
  await sleep(45000); // let the opening auction settle
  const done = await q1("select 1 from pilot.exec_tests where side='sell' and status='filled'");
  if (done) throw new Error("execution test already completed; not repeating");
  const pos0 = await alpaca.positions(); const open0 = (await alpaca.openOrders()).filter((o: any) => o.symbol === SYM);
  if (pos0.some((p) => p.symbol === SYM) || open0.length) throw new Error("existing AAPL position/order present; not interfering");
  const acct0 = await alpaca.account();
  console.log("BEFORE:", { cash: acct0.cash, equity: acct0.equity, positions: pos0.length });
  const b = await alpaca.marketOrder(SYM, 1, "buy", `exectest-buy-${SYM}-${DAY}`);
  const bf = await waitFill(b.id, "buy"); await rec("buy", bf, "isolated execution test");
  console.log("BUY FILLED:", { id: bf.id, submitted: bf.submitted_at, filled_at: bf.filled_at, price: bf.filled_avg_price, qty: bf.filled_qty });
  const mid = await alpaca.positions(); const acctM = await alpaca.account();
  console.log("AFTER BUY:", { aapl_position: mid.find((p) => p.symbol === SYM)?.qty ?? 0, cash: acctM.cash });
  const s = await alpaca.marketOrder(SYM, 1, "sell", `exectest-sell-${SYM}-${DAY}`);
  const sf = await waitFill(s.id, "sell"); await rec("sell", sf, "isolated execution test");
  console.log("SELL FILLED:", { id: sf.id, submitted: sf.submitted_at, filled_at: sf.filled_at, price: sf.filled_avg_price, qty: sf.filled_qty });
  await sleep(3000);
  const acct1 = await alpaca.account(); const pos1 = await alpaca.positions();
  const pnl = (+sf.filled_avg_price - +bf.filled_avg_price) * 1;
  console.log("AFTER SELL:", { aapl_position: pos1.find((p) => p.symbol === SYM)?.qty ?? 0, positions: pos1.length, cash: acct1.cash, equity: acct1.equity, cash_change: +(acct1.cash - acct0.cash).toFixed(4), realised_pnl: +pnl.toFixed(4) });
  await pool().end();
})().catch(async (e) => { console.log("ABORT:", e.message); await pool().end().catch(() => {}); process.exit(1); });
