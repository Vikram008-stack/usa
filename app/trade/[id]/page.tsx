import { alpaca } from "@/lib/alpaca";
import { q1 } from "@/lib/db";
import { usd, fmtT, cls, pct } from "@/lib/view";
import Chart from "@/components/Chart";
import LivePrice from "@/components/LivePrice";
import { notFound } from "next/navigation";
export const dynamic = "force-dynamic";
export default async function Trade({ params }: { params: Promise<{ id: string }> }) {
  const id = parseInt((await params).id, 10);
  if (!Number.isFinite(id)) notFound();
  const t = await q1<any>("select * from pilot.trades where id=$1", [id]);
  if (!t) notFound();
  const from = new Date(new Date(t.opened_at).getTime() - 864e5).toISOString();
  let bars: any[] = [];
  try { bars = await alpaca.bars(t.symbol, "5Min", from, 600); } catch {}
  const end = t.closed_at ? new Date(t.closed_at).getTime() + 36e5 : Infinity;
  bars = bars.filter((b: any) => new Date(b.t).getTime() <= end);
  const marks = [{ t: t.opened_at, p: +t.entry_price, label: "BUY", color: "#2ecc8f" }, ...(t.closed_at ? [{ t: t.closed_at, p: +t.exit_price, label: "SELL", color: "#ff6b6b" }] : [])];
  const ret = t.exit_price ? ((+t.exit_price / +t.entry_price) - 1) * 100 : null;
  return (<div><h1><a href={`/stock/${t.symbol}`}>{t.symbol}</a> — trade #{t.id}</h1>
    <p className="sub">{t.status} · opened {fmtT(t.opened_at)}{t.closed_at && ` · closed ${fmtT(t.closed_at)}`} {t.status === "open" && <> · <LivePrice symbols={[t.symbol]} entry={+t.entry_price} /></>}</p>
    <Chart bars={bars.map((b: any) => ({ t: b.t, c: b.c }))} marks={marks} lines={[{ p: +t.stop_price, label: "stop", color: "#ff6b6b" }, { p: +t.target_price, label: "target", color: "#2ecc8f" }]} />
    <div className="grid" style={{ marginTop: 14 }}>
      <div className="card"><div className="k">Entry</div><div className="v">{usd(+t.entry_price)}</div></div>
      <div className="card"><div className="k">Quantity</div><div className="v">{t.qty}</div></div>
      <div className="card"><div className="k">Exit</div><div className="v">{t.exit_price ? usd(+t.exit_price) : "—"}</div></div>
      <div className="card"><div className="k">P&L</div><div className={"v " + (t.pnl != null ? cls(+t.pnl) : "")}>{t.pnl != null ? `${usd(+t.pnl)} (${pct(ret!)})` : "—"}</div></div>
    </div>
    <h2>Why this trade</h2><pre className="memo">{t.memo}</pre>
    <p>Source: <a href={t.news_url} target="_blank" rel="noreferrer">{t.publisher}</a>{t.exit_reason && <> · Exit: {t.exit_reason}</>}</p></div>);
}
