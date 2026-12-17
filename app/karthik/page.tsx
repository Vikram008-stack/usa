import { portfolio, usd, pct, cls, fmtT } from "@/lib/view";
import { q } from "@/lib/db";
import { currentRules, listRules } from "@/lib/rules";
import Pager from "@/components/Pager";
import LivePrice from "@/components/LivePrice";
import Equity from "@/components/Equity";
import { dailyTarget } from "@/lib/target";
export const dynamic = "force-dynamic";
const Tier = ({ t }: { t: number }) => <span className={"pill t" + t}>{t ? "Tier " + t : "untrusted"}</span>;
const Src = ({ url, ok, children }: { url: string; ok: boolean | null; children: any }) => ok ? <a href={url} target="_blank" rel="noreferrer">{children}</a> : <span>{children} <span className="mut">(link not verified)</span></span>;

export default async function Karthik() {
  const p = await portfolio();
  const { version, rules } = await currentRules();
  const [decisions, rulesHist, news, trust, mails, cost, lastRun, execTests, v2c, funnel, tg] = await Promise.all([
    q<any>("select d.*, n.url, n.link_ok from pilot.decisions d left join pilot.news_items n on n.id=d.news_id order by d.ts desc limit 120"),
    listRules(),
    q<any>("select n.*, (select count(*) from pilot.signals s where s.news_id=n.id and s.quote_ok) sig from pilot.news_items n order by n.fetched_at desc limit 120"),
    q<any>("select * from pilot.publisher_trust order by score desc"),
    q<any>("select * from pilot.emails order by ts desc limit 60"),
    q<any>("select day, count(*) calls, sum(tokens_in) tin, sum(tokens_out) tout, sum(cost_usd) cost, count(*) filter (where not ok) failed from pilot.ai_usage group by day order by day desc"),
    q<any>("select ts, summary from pilot.run_log order by id desc limit 1"),
    q<any>("select * from pilot.exec_tests order by id desc limit 20"),
    q<any>("select c.*, n.title from pilot.v2_candidates c join pilot.news_items n on n.id=c.news_id order by c.last_eval desc limit 40"),
    q<any>("select status, count(*) n from pilot.news_items group by 1 order by 2 desc"),
    dailyTarget(),
  ]);
  const scan = await q<any>("select date_trunc('hour', fetched_at) h, count(*) n, count(*) filter (where status='flagged') f, count(*) filter (where status='analyzed') a from pilot.news_items group by 1 order by 1 desc limit 48");
  const trustRows = await q<any>("select publisher, max(tier) tier, count(*) items from pilot.news_items group by 1 order by 3 desc limit 40");
  const tmap = new Map(trust.map((t: any) => [t.publisher, t]));
  const syms = p.positions.map((x: any) => x.symbol);
  return (<div>
    <h1>Karthik — full detail</h1>
    <p className="sub">Last cycle: {lastRun[0] ? fmtT(lastRun[0].ts) : "none yet"} · rules v{version}{rules.paused ? " · NEW BUYS PAUSED" : ""}</p>
    <div className="grid">
      <div className="card"><div className="k">Portfolio value</div><div className="v">{usd(p.acct.equity)}</div></div>
      <div className="card"><div className="k">P&L since start</div><div className={"v " + cls(p.total)}>{usd(p.total)} <span style={{ fontSize: 14 }}>{pct(p.total / 1000)}</span></div></div>
      <div className="card"><div className="k">Cash</div><div className="v">{usd(p.acct.cash)}</div></div>
      <div className="card"><div className="k">Completed / open trades</div><div className="v">{p.closed.length} / {p.openT.length}</div></div>
    </div>
    <h2>Portfolio value</h2><Equity snaps={p.snaps} />

    <h2>Open positions {syms.length > 0 && <span style={{ fontSize: 13, fontWeight: 400 }}><LivePrice symbols={syms} /></span>}</h2>
    <Pager head={["Stock", "Qty", "Entry", "Now", "P&L", "Stop / target", "Why"]} rows={p.openT.map((t: any) => <tr key={t.id}>
      <td><a href={`/trade/${t.id}`}>{t.symbol}</a><div className="mut">{t.status}</div></td><td>{t.qty}</td><td>{usd(+t.entry_price)}</td>
      <td>{t.live ? usd(t.live.current_price) : "—"}</td><td className={t.live ? cls(t.live.unrealized_pl) : ""}>{t.live ? usd(t.live.unrealized_pl) : "—"}</td>
      <td>{usd(+t.stop_price)} / {usd(+t.target_price)}</td><td>{t.reason} <a href={t.news_url} target="_blank" rel="noreferrer">source</a></td></tr>)} empty="No open positions." />

    <h2>All trades (with reason, source and trust score)</h2>
    <Pager head={["Trade", "Opened", "Status / exit", "P&L", "Reason", "Source (trust)"]} rows={p.trades.map((t: any) => { const tr = tmap.get(t.publisher) as any; return <tr key={t.id}>
      <td><a href={`/trade/${t.id}`}>#{t.id} {t.symbol}</a></td><td>{fmtT(t.opened_at)}</td><td>{t.status}{t.exit_reason && <div className="mut">{t.exit_reason}</div>}</td>
      <td className={t.pnl != null ? cls(+t.pnl) : ""}>{t.pnl != null ? usd(+t.pnl) : "—"}</td><td>{t.reason}</td>
      <td><a href={t.news_url} target="_blank" rel="noreferrer">{t.publisher}</a> <span className="pill">{tr ? (+tr.score).toFixed(2) : "0.50"}</span></td></tr>; })} empty="No trades yet — the agent only trades on qualifying news." />

    <h2>Daily purchase target (planning only; no purchase is ever forced)</h2>
    <div className="stat">
      <div><span>Today&apos;s target</span><b>{tg.today_target}</b></div>
      <div><span>Today&apos;s purchases</span><b>{tg.today_actual}</b></div>
      <div><span>Still required (to reach 20)</span><b>{tg.required}</b></div>
      <div><span>Completed trades</span><b>{tg.completed} / {tg.objective}</b></div>
      <div><span>Open + pending</span><b>{tg.open + tg.pending}</b></div>
      <div><span>Sessions left</span><b>{tg.sessions_left}</b></div>
    </div>
    <p className="mut">Feasibility: <b>{tg.feasibility}</b>. {tg.feasibility_note} Plan: {tg.sessions.map((x: any) => `${x.date}${x.final ? " (final)" : ""} ${x.target}/${x.cap}`).join(" · ") || "none"}. Position room now: {tg.position_room}.</p>
    <h2>Opportunity funnel and watchlist (experimental rubrics V2/V3, shadow mode unless activated)</h2>
    <p className="mut">News by outcome: {funnel.map((f: any) => `${f.status} ${f.n}`).join(" · ")}</p>
    <Pager head={["Stock", "Rubric", "Stage", "Score (first → now)", "Risk", "Missing", "Required", "Next check"]} rows={v2c.map((c: any) => <tr key={c.id}><td>{c.symbol}</td><td>{c.rubric}</td><td>{c.stage}{c.mode === "shadow" ? " (shadow)" : ""}</td><td>{c.original_score ? (+c.original_score).toFixed(1) : "—"} → {c.score ? (+c.score).toFixed(1) : "—"}</td><td>{c.risk ? (+c.risk).toFixed(0) : "—"}</td><td>{c.missing ?? c.reason ?? "—"}</td><td>{c.required ?? "—"}</td><td>{c.next_eval ? fmtT(c.next_eval) : "—"}</td></tr>)} empty="No candidates evaluated yet." />
    <h2>Execution test (separate from the news strategy; not counted)</h2>
    <Pager head={["When", "Side", "Stock", "Qty", "Fill", "Status", "Order id"]} rows={execTests.map((e: any) => <tr key={e.id}><td>{fmtT(e.filled_at ?? e.ts)}</td><td>{e.side}</td><td>{e.symbol}</td><td>{e.qty}</td><td>{e.fill_price ? usd(+e.fill_price) : "—"}</td><td>{e.status}</td><td className="mut">{String(e.order_id).slice(0, 8)}…</td></tr>)} empty="No execution test has been run." />

    <h2>Decisions log (including rejections)</h2>
    <Pager head={["When", "Stock", "Action", "Result", "Reason"]} rows={decisions.map((d: any) => <tr key={d.id}>
      <td>{fmtT(d.ts)}</td><td>{d.symbol}</td><td>{d.action}</td><td><span className={"pill " + (d.accepted ? "ok" : "bad")}>{d.accepted ? "done" : "rejected"}</span></td>
      <td>{d.reason}{d.url && d.link_ok && <> · <a href={d.url} target="_blank" rel="noreferrer">news</a></>}</td></tr>)} empty="No decisions logged yet." />

    <h2>Current rules (v{version})</h2>
    <div className="card" style={{ lineHeight: 1.8 }}>Size {(rules.position_pct * 100).toFixed(1)}% <span className="mut">(hard cap 10%)</span> · stop {(rules.stop_pct * 100).toFixed(1)}% · target {(rules.target_pct * 100).toFixed(1)}% · max hold {rules.max_hold_days} trading days · min confidence {rules.min_confidence} · min importance {rules.min_importance} · max {rules.max_new_trades_per_day} new trades/day · max {rules.max_open_positions} positions · cash buffer {(rules.cash_buffer_pct * 100).toFixed(0)}% · banned: {[...rules.banned_symbols, ...rules.banned_sectors].join(", ") || "none"}</div>
    <h2>Rule version history</h2>
    <Pager head={["Version", "When", "Source", "Change"]} rows={rulesHist.map((r: any) => <tr key={r.version}><td>v{r.version}</td><td>{fmtT(r.created_at)}</td><td>{r.source}</td><td>{r.summary}</td></tr>)} />

    <h2>News scans (hourly)</h2>
    <Pager head={["Hour (ET)", "Items stored", "Analysed", "Flagged"]} rows={scan.map((s: any) => <tr key={s.h}><td>{fmtT(s.h)}</td><td>{s.n}</td><td>{s.a}</td><td>{+s.f ? <span className="warn">{s.f}</span> : 0}</td></tr>)} />
    <h2>Recent news items</h2>
    <Pager head={["Published", "Publisher", "Headline", "Stocks", "Status"]} rows={news.map((n: any) => <tr key={n.id}>
      <td>{fmtT(n.published_at)}</td><td><Tier t={n.tier} /> {n.publisher}</td><td><Src url={n.url} ok={n.link_ok === true && n.status !== "flagged"}>{n.title}</Src></td><td>{(n.symbols ?? []).join(", ")}</td>
      <td><span className={"pill " + (n.status === "flagged" ? "bad" : n.status === "analyzed" ? "ok" : "")}>{n.status}</span></td></tr>)} />

    <h2>Publisher trust and reliability</h2>
    <Pager head={["Publisher", "Tier", "Items read", "Trust", "Closed trades", "Wins", "Status"]} rows={trustRows.map((r: any) => { const t = tmap.get(r.publisher) as any; return <tr key={r.publisher}>
      <td>{r.publisher}</td><td><Tier t={+r.tier} /></td><td>{r.items}</td><td>{t ? (+t.score).toFixed(2) : "0.50 (neutral)"}</td><td>{t?.n_closed ?? 0}</td><td>{t?.wins ?? 0}</td><td>{t?.blocked ? <span className="pill bad">blocked</span> : <span className="pill ok">allowed</span>}</td></tr>; })} />

    <h2>Emails received and sent</h2>
    <Pager head={["When", "Dir", "From → To", "Subject", "Class / outcome"]} rows={mails.map((m: any) => <tr key={m.id}><td>{fmtT(m.ts)}</td><td>{m.direction}</td><td className="mut">{m.from_addr} → {m.to_addr}</td><td>{m.subject}</td><td>{m.klass && <span className="pill">{m.klass}</span>} {m.outcome}</td></tr>)} empty="No emails yet." />

    <h2>Daily running cost (AI usage, estimated)</h2>
    <Pager head={["Day", "AI calls", "Tokens in / out", "Est. cost (USD)", "Failed"]} rows={cost.map((c: any) => <tr key={c.day}><td>{new Date(c.day).toISOString().slice(0, 10)}</td><td>{c.calls}</td><td>{c.tin} / {c.tout}</td><td>${(+c.cost).toFixed(4)}</td><td>{c.failed}</td></tr>)} />
  </div>);
}
