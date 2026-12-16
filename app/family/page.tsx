import { portfolio, usd, pct, cls } from "@/lib/view";
import Pager from "@/components/Pager";
import Equity from "@/components/Equity";
export const dynamic = "force-dynamic";
const SHARE = 1 / 14;
export default async function Family() {
  const p = await portfolio();
  const eq = p.acct.equity * SHARE, start = 100000 * SHARE;
  return (<div><h1>Family 1 — your share of the pilot</h1><p className="sub">Pro-rata 1/14th ({(SHARE * 100).toFixed(2)}%) of the pilot portfolio. Paper money only. This page shows no other family&apos;s data.</p>
    <div className="grid">
      <div className="card"><div className="k">Your value</div><div className="v">{usd(eq)}</div></div>
      <div className="card"><div className="k">Profit / loss</div><div className={"v " + cls(eq - start)}>{usd(eq - start)} <span style={{ fontSize: 14 }}>{pct(((eq - start) / start) * 100)}</span></div></div>
      <div className="card"><div className="k">Cash</div><div className="v">{usd(p.acct.cash * SHARE)}</div></div>
    </div>
    <h2>Your holdings</h2>
    <Pager head={["Stock", "Your shares", "Value", "P&L"]} rows={p.positions.map((x: any) => <tr key={x.symbol}><td><a href={`/stock/${x.symbol}`}>{x.symbol}</a></td><td>{(x.qty * SHARE).toFixed(2)}</td><td>{usd(x.market_value * SHARE)}</td><td className={cls(x.unrealized_pl)}>{usd(x.unrealized_pl * SHARE)}</td></tr>)} empty="Nothing is held right now." />
    <h2>Portfolio value</h2><Equity snaps={p.snaps} scale={SHARE} /></div>);
}
