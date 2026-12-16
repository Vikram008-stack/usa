import { portfolio, usd, pct, cls } from "@/lib/view";
export const dynamic = "force-dynamic";
export default async function Home() {
  const p = await portfolio();
  return (<div>
    <div className="hero">
      <h1>The News-Driven Pilot</h1>
      <p className="sub">An autonomous trading agent for Anchorline Capital. Every trade is caused by a specific, linked piece of news, sized inside hard limits, and explained in writing. Paper money only.</p>
      <div className="stat">
        <div><b>{usd(p.acct.equity)}</b><span>Portfolio value</span></div>
        <div><b className={cls(p.total)}>{pct((p.total / 100000) * 100)}</b><span>Return</span></div>
        <div><b>{p.closed.length}</b><span>Completed trades</span></div>
        <div><b>{p.openT.length}</b><span>Open positions</span></div>
      </div>
    </div>
    <h2>Choose a view</h2>
    <div className="grid">
      <a className="card role" href="/karthik"><div className="k">Head of Investments</div><div className="v">Karthik</div><div className="mut">Every trade, reason, source link, rules, news scans, publisher trust, emails and cost.</div><div className="go">Open full detail →</div></a>
      <a className="card role" href="/family"><div className="k">Representative family</div><div className="v">Family 1 of 14</div><div className="mut">Your pro-rata share: value, profit and loss, and holdings.</div><div className="go">Open family view →</div></a>
      <a className="card role" href="/anand"><div className="k">Principal</div><div className="v">Mr Anand</div><div className="mut">Total value, return, completed trades, best and worst, what is held.</div><div className="go">Open summary →</div></a>
    </div>
  </div>);
}
