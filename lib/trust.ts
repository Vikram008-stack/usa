import { q } from "./db";

/** Recompute publisher trust: closed trades count fully, open trades provisionally (half weight). Neutral = 0.5. */
export async function updateTrust(livePrices: Record<string, number> = {}) {
  const closed = await q<any>("select publisher, entry_price, exit_price from pilot.trades where status='closed' and publisher is not null");
  const open = await q<any>("select publisher, symbol, entry_price from pilot.trades where status='open' and publisher is not null");
  const agg: Record<string, { c: number; sc: number; o: number; so: number; w: number }> = {};
  const get = (p: string) => (agg[p] ??= { c: 0, sc: 0, o: 0, so: 0, w: 0 });
  for (const t of closed) { const a = get(t.publisher); const r = ((+t.exit_price - +t.entry_price) / +t.entry_price) * 100; a.c++; a.sc += r / 6; if (r > 0) a.w++; }
  for (const t of open) { const px = livePrices[t.symbol]; if (!px) continue; const a = get(t.publisher); a.o++; a.so += (((px - +t.entry_price) / +t.entry_price) * 100) / 12; }
  for (const [p, a] of Object.entries(agg)) {
    const score = Math.min(1, Math.max(0, 0.5 + (a.sc + a.so) / (a.c + a.o + 2)));
    const blocked = a.c >= 3 && score < 0.3;
    await q(
      `insert into pilot.publisher_trust(publisher,score,n_closed,n_open_signal,wins,blocked) values($1,$2,$3,$4,$5,$6)
       on conflict(publisher) do update set score=$2,n_closed=$3,n_open_signal=$4,wins=$5,blocked=$6,updated_at=now()`,
      [p, score, a.c, a.o, a.w, blocked]);
  }
}
export async function trustOf(publisher: string): Promise<{ score: number; blocked: boolean }> {
  const r = (await q<any>("select score, blocked from pilot.publisher_trust where publisher=$1", [publisher]))[0];
  return r ? { score: +r.score, blocked: r.blocked } : { score: 0.5, blocked: false };
}
