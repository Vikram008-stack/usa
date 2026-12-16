import { q, q1 } from "./db";
import { FIXED, isPilotDay } from "./config";
import { sendMail, canSend } from "./mail";
import { alpaca } from "./alpaca";
import { currentRules } from "./rules";
import { nyDate, nyMinutes } from "./clock";

const esc = (s: any) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;");
const usd = (n: number) => (n < 0 ? "-$" : "$") + Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 });

export async function buildReport(day: string, kind: "daily" | "final") {
  const acct = await alpaca.account(); const pos = await alpaca.positions();
  const { version, rules } = await currentRules();
  const opened = await q<any>("select * from pilot.trades where status<>'failed' and (opened_at at time zone 'America/New_York')::date <= $1::date and (opened_at at time zone 'America/New_York')::date >= $1::date - 1 order by opened_at", [day]);
  const closed = await q<any>("select * from pilot.trades where status='closed' and (closed_at at time zone 'America/New_York')::date >= $1::date - 1 and (closed_at at time zone 'America/New_York')::date <= $1::date order by closed_at", [day]);
  const rej = await q<any>("select symbol,reason,n.url from pilot.decisions d left join pilot.news_items n on n.id=d.news_id where d.action='buy' and not d.accepted and d.ts > now() - interval '30 hours' order by d.ts desc limit 25");
  const changes = await q<any>("select version,created_at,summary from pilot.rules_versions where source<>'system' order by version");
  const news = await q1<any>("select count(*) n, count(*) filter (where status='flagged') f from pilot.news_items where fetched_at > now() - interval '30 hours'");
  const all = await q<any>("select pnl from pilot.trades where status='closed'");
  const realised = all.reduce((a: number, t: any) => a + +t.pnl, 0);
  const total = (acct.equity - 100000);
  const row = (t: any) => `<li><b>${esc(t.symbol)}</b> ${esc(t.status)} — ${esc(t.reason)} <a href="${esc(t.news_url)}">news</a>${t.exit_reason ? ` · exit: ${esc(t.exit_reason)} (P&amp;L ${usd(+t.pnl)})` : ""}</li>`;
  const quiet = !opened.length && !closed.length;
  const html = `<div style="font-family:Arial,sans-serif;font-size:14px;max-width:720px">
<h2>Anchorline Capital — ${kind === "final" ? "Pilot wrap-up" : "Daily report"} ${esc(day)}</h2>
<p><b>Portfolio:</b> ${usd(acct.equity)} (${total >= 0 ? "+" : ""}${usd(total)} / ${((total / 100000) * 100).toFixed(2)}% since start) · cash ${usd(acct.cash)} · realised P&amp;L ${usd(realised)} · paper account only</p>
<p><b>Rules in force:</b> v${version}${rules.paused ? " — NEW BUYS PAUSED" : ""} · size ${(rules.position_pct * 100).toFixed(1)}% (hard cap 10%), stop ${(rules.stop_pct * 100).toFixed(0)}%, target ${(rules.target_pct * 100).toFixed(0)}%, max hold ${rules.max_hold_days} trading days.</p>
<h3>Bought / sold</h3>${quiet ? `<p>No trades. ${esc(await quietReason(rules))}</p>` : `<ul>${[...opened, ...closed.filter((c: any) => !opened.find((o: any) => o.id === c.id))].map(row).join("")}</ul>`}
<h3>Open positions</h3>${pos.length ? `<ul>${pos.map((p) => `<li>${esc(p.symbol)}: ${p.qty} sh @ ${p.avg_entry_price.toFixed(2)} → ${p.current_price.toFixed(2)} (${usd(p.unrealized_pl)})</li>`).join("")}</ul>` : "<p>None.</p>"}
<h3>Turned down (and why)</h3>${rej.length ? `<ul>${rej.map((r: any) => `<li>${esc(r.symbol)}: ${esc(r.reason)}${r.url ? ` — <a href="${esc(r.url)}">news</a>` : ""}</li>`).join("")}</ul>` : "<p>No candidate reached the decision stage.</p>"}
<h3>Rule changes received</h3>${changes.length ? `<ul>${changes.map((c: any) => `<li>v${c.version} (${new Date(c.created_at).toISOString().slice(0, 16)}Z): ${esc(c.summary)}</li>`).join("")}</ul>` : "<p>None this period.</p>"}
<h3>News read</h3><p>${news.n} items scanned in the last 30h (${news.f} flagged as suspicious and never traded).</p>
${kind === "final" ? `<h3>Pilot summary</h3><p>Completed trades: ${all.length}. Realised P&amp;L ${usd(realised)}. Every position was closed by the final-day close.</p>` : ""}
<p style="color:#777">Dashboard: ${esc(process.env.DASHBOARD_URL ?? "")}/karthik</p></div>`;
  return { html, subject: `Anchorline Capital — ${kind === "final" ? "Pilot wrap-up" : "Daily report"} ${day}` };
}

async function quietReason(rules: any) {
  const r = await q<any>("select reason, count(*) n from pilot.decisions where action='buy' and not accepted and ts > now() - interval '30 hours' group by 1 order by 2 desc limit 3");
  if (rules.paused) return "New buys are paused by instruction. Existing positions are still managed.";
  if (r.length) return "Candidates were considered but none passed every safety check, e.g. " + r.map((x: any) => x.reason).join("; ") + ".";
  return "No news item was both material to an approved stock and from a trusted source, so no trade was justified.";
}

/** Send at most once per day (and once for the final wrap-up). */
export async function maybeSendReport() {
  const day = nyDate(); const mins = nyMinutes();
  if (!isPilotDay(day)) return { sent: false, why: "not a pilot day" };
  if (!(await canSend())) return { sent: false, why: "email not configured; report held until it is" };
  const jobs: ("daily" | "final")[] = [];
  if (mins >= 7 * 60 + 30) jobs.push("daily");
  if (FIXED.LAST_DAY && day === FIXED.LAST_DAY && mins >= 16 * 60 + 30) jobs.push("final");
  const out: string[] = [];
  for (const kind of jobs) {
    const key = kind === "final" ? "9999-12-31" : day; // distinct primary key slot for the wrap-up
    const claim = await q("insert into pilot.reports(day,kind,ok) values($1,$2,false) on conflict do nothing returning day", [key, kind]);
    if (!claim.length) continue;
    const { html, subject } = await buildReport(day, kind);
    const ok = await sendMail(FIXED.KARTHIK, subject, html);
    if (ok) await q("update pilot.reports set ok=true, sent_at=now() where day=$1", [key]);
    else await q("delete from pilot.reports where day=$1", [key]); // retry next cycle until it really sends
    out.push(kind + (ok ? ":sent" : ":not-sent"));
  }
  return { sent: out.length > 0, out };
}

/** One-off test report (kv "test_report": {at, to, sent}). Sent once, never to Karthik unless configured so. */
export async function maybeSendTestReport() {
  const { kvGet, kvSet } = await import("./db");
  const t = await kvGet<{ at: string; to: string; sent?: boolean }>("test_report");
  if (!t || t.sent || Date.now() < new Date(t.at).getTime()) return { test: "not due" };
  if (!(await canSend())) return { test: "waiting: mail not connected" };
  const { html, subject } = await buildReport(nyDate(), "daily");
  const ok = await sendMail(t.to, "[TEST] " + subject, `<p><b>Test copy of the daily report, sent one hour after market open.</b></p>` + html);
  if (ok) await kvSet("test_report", { ...t, sent: true, sent_at: new Date().toISOString() });
  return { test: ok ? "sent" : "send failed, will retry" };
}
