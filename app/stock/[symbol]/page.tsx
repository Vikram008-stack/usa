import { alpaca } from "@/lib/alpaca";
import { q } from "@/lib/db";
import { usd, fmtT, cls } from "@/lib/view";
import Chart from "@/components/Chart";
import LivePrice from "@/components/LivePrice";
import Pager from "@/components/Pager";
export const dynamic = "force-dynamic";
export default async function Stock({ params }: { params: Promise<{ symbol: string }> }) {
  const symbol = (await params).symbol.toUpperCase().replace(/[^A-Z]/g, "").slice(0, 5);
  let bars: any[] = [];
  try { bars = await alpaca.bars(symbol, "15Min", new Date(Date.now() - 5 * 864e5).toISOString(), 300); } catch {}
  const trades = await q<any>("select * from pilot.trades where symbol=$1 and status<>'failed' order by opened_at", [symbol]);
  const news = await q<any>("select n.*, s.direction, s.reason from pilot.news_items n left join pilot.signals s on s.news_id=n.id and s.symbol=$1 where $1=any(n.symbols) order by n.published_at desc limit 40", [symbol]);
  const marks = trades.flatMap((t: any) => [{ t: t.opened_at, p: +t.entry_price, label: "BUY", color: "#2ecc8f" }, ...(t.closed_at ? [{ t: t.closed_at, p: +t.exit_price, label: "SELL", color: "#ff6b6b" }] : [])]);
  return (<div><h1>{symbol}</h1><p className="sub"><LivePrice symbols={[symbol]} /></p>
    <Chart bars={bars.map((b: any) => ({ t: b.t, c: b.c }))} marks={marks} />
    <h2>Pilot trades in {symbol}</h2>
    <Pager head={["Trade", "Opened", "Status", "P&L", "Reason"]} rows={trades.map((t: any) => <tr key={t.id}><td><a href={`/trade/${t.id}`}>#{t.id}</a></td><td>{fmtT(t.opened_at)}</td><td>{t.status}</td><td className={t.pnl != null ? cls(+t.pnl) : ""}>{t.pnl != null ? usd(+t.pnl) : "—"}</td><td>{t.reason}</td></tr>)} empty="No pilot trades in this stock." />
    <h2>News on {symbol}</h2>
    <Pager head={["Published", "Publisher", "Headline", "Signal"]} rows={news.map((n: any) => <tr key={n.id}><td>{fmtT(n.published_at)}</td><td>{n.publisher}</td><td>{n.link_ok === true && n.status !== "flagged" ? <a href={n.url} target="_blank" rel="noreferrer">{n.title}</a> : n.title}</td><td>{n.direction ?? <span className="mut">{n.status}</span>}</td></tr>)} empty="No recent news." /></div>);
}
