import { q, q1 } from "./db";
import { activeRubric, V2 } from "./rubric";
import { smoothTrust } from "./score";

/** Recompute publisher trust.
 *  V1: closed trades count fully, open trades provisionally (half weight); neutral = 0.5.
 *  V2: smoothed reliability (5 + wins) / (10 + closed), closed trades only, plus average realised return. */
export async function updateTrust(livePrices: Record<string, number> = {}) {
  const v2 = (await activeRubric()) === V2.id;
  const closed = await q<any>("select publisher, entry_price, exit_price from pilot.trades where status='closed' and publisher is not null");
  const open = await q<any>("select publisher, symbol, entry_price from pilot.trades where status='open' and publisher is not null");
  const agg: Record<string, { c: number; sc: number; o: number; so: number; w: number; ret: number }> = {};
  const get = (p: string) => (agg[p] ??= { c: 0, sc: 0, o: 0, so: 0, w: 0, ret: 0 });
  for (const t of closed) { const a = get(t.publisher); const r = ((+t.exit_price - +t.entry_price) / +t.entry_price) * 100; a.c++; a.sc += r / 6; a.ret += r; if (r > 0) a.w++; }
  for (const t of open) { const px = livePrices[t.symbol]; if (!px) continue; const a = get(t.publisher); a.o++; a.so += (((px - +t.entry_price) / +t.entry_price) * 100) / 12; }
  for (const [p, a] of Object.entries(agg)) {
    const score = v2 ? smoothTrust(a.w, a.c) : Math.min(1, Math.max(0, 0.5 + (a.sc + a.so) / (a.c + a.o + 2)));
    const blocked = a.c >= 3 && score < 0.3;
    await q(
      `insert into pilot.publisher_trust(publisher,score,n_closed,n_open_signal,wins,blocked,avg_return) values($1,$2,$3,$4,$5,$6,$7)
       on conflict(publisher) do update set score=$2,n_closed=$3,n_open_signal=$4,wins=$5,blocked=$6,avg_return=$7,updated_at=now()`,
      [p, score, a.c, a.o, a.w, blocked, a.c ? a.ret / a.c : null]);
  }
}
export async function trustOf(publisher: string): Promise<{ score: number; blocked: boolean }> {
  const r = (await q<any>("select score, blocked from pilot.publisher_trust where publisher=$1", [publisher]))[0];
  return r ? { score: +r.score, blocked: r.blocked } : { score: 0.5, blocked: false };
}

/** On every closed trade store previous trust, new trust, trade, timestamp, sample size (and average return). */
export async function recordTrustOnClose(tradeId: number) {
  const t = await q1<any>("select publisher from pilot.trades where id=$1", [tradeId]);
  if (!t?.publisher) return;
  const prev = (await trustOf(t.publisher)).score;
  const rows = await q<any>("select entry_price, exit_price from pilot.trades where status='closed' and publisher=$1", [t.publisher]);
  const rets = rows.map((r: any) => ((+r.exit_price - +r.entry_price) / +r.entry_price) * 100);
  const wins = rets.filter((x: number) => x > 0).length;
  const next = smoothTrust(wins, rows.length); // smoothed value recorded for both rubrics (V1 keeps its own live score)
  await q("insert into pilot.trust_history(publisher,prev_trust,new_trust,trade_id,n_closed,avg_return) values($1,$2,$3,$4,$5,$6)", [t.publisher, prev, next, tradeId, rows.length, rets.length ? rets.reduce((a: number, b: number) => a + b, 0) / rets.length : null]);
}
