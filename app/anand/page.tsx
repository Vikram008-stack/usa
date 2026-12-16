import { portfolio, usd, pct, cls, fmtT } from "@/lib/view";
import LivePrice from "@/components/LivePrice";
import Equity from "@/components/Equity";
export const dynamic = "force-dynamic";
export default async function Anand() {
  const p = await portfolio();
  const t = (x: any) => x ? <span><a href={`/trade/${x.id}`}>{x.symbol}</a> <span className={cls(+x.pnl)}>{usd(+x.pnl)} ({pct(x.ret)})</span></span> : <span className="mut">none yet</span>;
  return (<div><h1>Mr Anand — Pilot summary</h1><p className="sub">Paper account, practice money only.</p>
    <div className="grid">
      <div className="card"><div className="k">Total value</div><div className="v">{usd(p.acct.equity)}</div></div>
      <div className="card"><div className="k">Return</div><div className={"v " + cls(p.total)}>{pct((p.total / 100000) * 100)}</div></div>
      <div className="card"><div className="k">Completed trades</div><div className="v">{p.closed.length}</div></div>
      <div className="card"><div className="k">Best trade</div><div className="v" style={{ fontSize: 16 }}>{t(p.best)}</div></div>
      <div className="card"><div className="k">Worst trade</div><div className="v" style={{ fontSize: 16 }}>{t(p.worst)}</div></div>
    </div>
    <h2>Currently held</h2>
    {p.positions.length ? <div className="card"><LivePrice symbols={p.positions.map((x: any) => x.symbol)} /></div> : <p className="mut">Nothing is held right now.</p>}
    <ul>{p.openT.map((o: any) => <li key={o.id}><a href={`/trade/${o.id}`}>{o.symbol}</a> — {o.qty} shares, opened {fmtT(o.opened_at)}</li>)}</ul>
    <h2>Portfolio value</h2><Equity snaps={p.snaps} /></div>);
}
