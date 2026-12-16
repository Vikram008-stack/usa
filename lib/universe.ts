import { alpaca } from "./alpaca";
import { q, q1, logError } from "./db";
import { V2 } from "./rubric";

const OK_EXCH = ["NYSE", "NASDAQ", "AMEX", "ARCA", "BATS", "NYSEARCA"];

/** Verified eligibility (cached 24h): exchange-listed US stock, Alpaca-tradable, price > $5, 20-day avg dollar volume >= $10M (SIP daily bars). */
export async function verifySymbol(sym: string): Promise<{ eligible: boolean; reason: string; price?: number; adv?: number }> {
  const c = await q1<any>("select * from pilot.universe where symbol=$1 and checked_at > now() - interval '24 hours'", [sym]);
  if (c) return { eligible: c.eligible, reason: c.reason, price: c.price ? +c.price : undefined, adv: c.adv_usd ? +c.adv_usd : undefined };
  let r: { eligible: boolean; reason: string; price?: number; adv?: number; name?: string };
  try {
    const a = await alpaca.asset(sym);
    if (!a) r = { eligible: false, reason: "not an Alpaca asset" };
    else if (a.status !== "active" || !a.tradable) r = { eligible: false, reason: "not tradable on Alpaca", name: a.name };
    else if (a.class !== "us_equity" || !OK_EXCH.includes(String(a.exchange).toUpperCase())) r = { eligible: false, reason: `exchange ${a.exchange} not eligible`, name: a.name };
    else {
      const end = new Date(Date.now() - 20 * 60000).toISOString();
      const start = new Date(Date.now() - 40 * 864e5).toISOString();
      const bars: any[] = await alpaca.barsRange(sym, "1Day", start, end, "sip", 60);
      const last = bars.slice(-V2.universe.adv_days);
      if (last.length < 10) r = { eligible: false, reason: "insufficient price history", name: a.name };
      else {
        const price = last[last.length - 1].c;
        const adv = last.reduce((x: number, b: any) => x + b.c * b.v, 0) / last.length;
        r = price <= V2.universe.min_price ? { eligible: false, reason: `price $${price.toFixed(2)} <= $5`, price, adv, name: a.name }
          : adv < V2.universe.min_adv_usd ? { eligible: false, reason: `avg dollar volume $${(adv / 1e6).toFixed(1)}M < $10M`, price, adv, name: a.name }
          : { eligible: true, reason: "verified", price, adv, name: a.name };
      }
    }
  } catch (e) { await logError("universe:" + sym, e); return { eligible: false, reason: "verification unavailable (retry)" }; }
  await q("insert into pilot.universe(symbol,eligible,reason,price,adv_usd,name) values($1,$2,$3,$4,$5,$6) on conflict(symbol) do update set eligible=$2,reason=$3,price=$4,adv_usd=$5,name=$6,checked_at=now()",
    [sym, r.eligible, r.reason, r.price ?? null, r.adv ?? null, r.name ?? null]);
  return r;
}

// ---- ticker resolution for articles with no symbols ----
let SEC: { byName: Map<string, { ticker: string; cik: number }[]> } | null = null;
const SUFFIX = /\b(inc|incorporated|corp|corporation|co|company|ltd|plc|holdings?|group|the|common stock)\b/g;
const normName = (t: string) => t.toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9 ]/g, " ").replace(SUFFIX, " ").replace(/\s+/g, " ").trim();
async function secMap() {
  if (SEC) return SEC;
  const r = await fetch("https://www.sec.gov/files/company_tickers.json", { headers: { "User-Agent": process.env.SEC_USER_AGENT || "AnchorlinePilot" }, signal: AbortSignal.timeout(15000) });
  const j: any = await r.json();
  const byName = new Map<string, { ticker: string; cik: number }[]>();
  for (const k of Object.keys(j)) {
    const e = j[k]; const n = normName(e.title);
    if (n.length < 4) continue;
    if (!byName.has(n)) byName.set(n, []);
    byName.get(n)!.push({ ticker: e.ticker, cik: e.cik_str });
  }
  SEC = { byName };
  return SEC;
}
/** Verified mapping only: explicit exchange-ticker patterns, else exact normalised company-name match.
 *  Ambiguous (different issuers) or unresolved mappings are rejected. */
export async function resolveSymbols(text: string): Promise<{ symbols: string[]; how: string }> {
  const out = new Set<string>();
  for (const m of text.matchAll(/\((?:NASDAQ|NYSE|NYSE American|NYSEARCA|Nasdaq(?: Global (?:Select )?Market)?)\s*:\s*([A-Z]{1,5}(?:\.[A-Z])?)\)/g)) out.add(m[1].replace(".", "-"));
  if (out.size) return { symbols: [...out].slice(0, V2.max_symbols_per_article), how: "exchange-ticker pattern" };
  try {
    const { byName } = await secMap();
    const t = " " + normName(text.slice(0, 200)) + " ";
    const hits = new Map<number, string>();
    for (const [name, arr] of byName) {
      if (name.length < 6 || !t.includes(" " + name + " ")) continue;
      const ciks = new Set(arr.map((x) => x.cik));
      if (ciks.size === 1) hits.set(arr[0].cik, arr.map((x) => x.ticker).sort((a, b) => a.length - b.length)[0]);
    }
    if (!hits.size) {
      // alias: the headline STARTS with a distinctive first word of exactly one issuer (e.g. "Americold ..."); ambiguous aliases are rejected
      const first = t.trim().split(" ")[0];
      if (first.length >= 7) {
        const owners = new Map<number, string>();
        for (const [name, arr] of byName) if (name.split(" ")[0] === first) for (const x of arr) owners.set(x.cik, owners.get(x.cik) && owners.get(x.cik)!.length <= x.ticker.length ? owners.get(x.cik)! : x.ticker);
        if (owners.size === 1) return { symbols: [...owners.values()], how: "verified company alias" };
      }
    }
    if (hits.size && hits.size <= V2.max_symbols_per_article) return { symbols: [...hits.values()], how: "verified company-name match" };
    if (hits.size > V2.max_symbols_per_article) return { symbols: [], how: "ambiguous: too many issuers" };
  } catch (e) { await logError("resolve", e); }
  return { symbols: [], how: "unresolved" };
}
