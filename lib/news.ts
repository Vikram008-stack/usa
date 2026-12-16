import crypto from "crypto";
import { alpaca } from "./alpaca";
import { FIXED, UNIVERSE } from "./config";
import { cleanText, injectionFlag } from "./safety";
import { q, q1, kvGet, kvSet, logError } from "./db";
import { sourceScore } from "./score";
import { resolveSymbols } from "./universe";

const T1 = ["sec.gov", "prnewswire.com", "businesswire.com", "globenewswire.com", "accessnewswire.com", "accesswire.com", "fda.gov", "federalreserve.gov", "treasury.gov", "bls.gov", "nasdaq.com/press-release"];
const T2 = ["reuters.com", "bloomberg.com", "wsj.com", "cnbc.com", "ft.com", "apnews.com", "barrons.com", "marketwatch.com", "nytimes.com", "washingtonpost.com", "economist.com"];
const T3 = ["benzinga.com", "seekingalpha.com", "fool.com", "investing.com", "yahoo.com", "thestreet.com", "zacks.com", "tipranks.com", "investorplace.com", "marketscreener.com", "stocktwits.com", "insidermonkey.com", "finviz.com"];

export function hostOf(url: string) { try { return new URL(url).hostname.toLowerCase().replace(/^www\./, ""); } catch { return ""; } }
export function publisherOf(url: string) {
  const h = hostOf(url);
  const parts = h.split(".");
  return parts.length > 2 && !/^(co|com)$/.test(parts[parts.length - 2]) ? parts.slice(-2).join(".") : h;
}
/** Tier by where the link REALLY points, ignoring the source label. */
export function tierOf(url: string): number {
  const h = hostOf(url);
  const hit = (l: string[]) => l.some((d) => h === d || h.endsWith("." + d));
  if (hit(T1) || /^(ir|investors?)\./.test(h)) return 1;
  if (hit(T2)) return 2;
  if (hit(T3)) return 3;
  return 0;
}

const nid = (s: string) => crypto.createHash("sha1").update(s).digest("hex").slice(0, 20);
const normTitle = (t: string) => t.toLowerCase().replace(/[^a-z0-9 ]/g, "").replace(/\s+/g, " ").trim();

function tag(x: string, t: string) {
  const m = x.match(new RegExp(`<${t}[^>]*>([\\s\\S]*?)</${t}>`, "i"));
  return m ? m[1].replace(/<!\[CDATA\[|\]\]>/g, "").trim() : "";
}
function rssItems(xml: string) {
  const items = xml.match(/<item[\s>][\s\S]*?<\/item>|<entry[\s>][\s\S]*?<\/entry>/gi) ?? [];
  return items.map((it) => {
    const link = tag(it, "link") || (it.match(/<link[^>]*href="([^"]+)"/i)?.[1] ?? "");
    return { title: cleanText(tag(it, "title"), 300), url: link.trim(), body: cleanText(tag(it, "description") || tag(it, "summary") || tag(it, "content"), 4000), date: tag(it, "pubDate") || tag(it, "updated") || tag(it, "published") };
  });
}
const UA = () => process.env.SEC_USER_AGENT || "AnchorlinePilot research";
async function get(url: string, ms = 12000) {
  const r = await fetch(url, { headers: { "User-Agent": UA(), Accept: "*/*" }, signal: AbortSignal.timeout(ms), cache: "no-store" });
  if (!r.ok) throw new Error(`${r.status} ${url}`);
  return r.text();
}

export type Raw = { source: string; title: string; url: string; body: string; date: Date; symbols: string[]; contextOnly?: boolean };

function tickersIn(text: string): string[] {
  const out = new Set<string>();
  for (const m of text.matchAll(/\((?:NASDAQ|NYSE|Nasdaq|NYSE American)\s*:\s*([A-Z.]{1,5})\)/g)) out.add(m[1].replace(".", "_"));
  return [...out].filter((s) => UNIVERSE.includes(s));
}

async function fromAlpaca(): Promise<Raw[]> {
  const start = new Date(Date.now() - FIXED.NEWS_MAX_AGE_HOURS * 3600e3).toISOString();
  const n = await alpaca.news(50, start);
  return n.map((x: any) => ({ source: "alpaca", title: cleanText(x.headline, 300), url: x.url, body: cleanText((x.summary || "") + " " + (x.content || ""), 4000), date: new Date(x.created_at), symbols: x.symbols ?? [] }));
}
async function fromRss(source: string, url: string, contextOnly = false): Promise<Raw[]> {
  const xml = await get(url);
  return rssItems(xml).filter((i) => i.url && i.title).map((i) => ({
    source, title: i.title, url: i.url, body: i.body, date: i.date ? new Date(i.date) : new Date(), symbols: tickersIn(i.title + " " + i.body), contextOnly,
  }));
}
let nameMap: Record<string, string> | null = null;
async function secNameMap() {
  if (nameMap) return nameMap;
  const c = await kvGet<Record<string, string>>("sec_name_map");
  if (c) return (nameMap = c);
  const j = JSON.parse(await get("https://www.sec.gov/files/company_tickers.json"));
  const m: Record<string, string> = {};
  for (const k of Object.keys(j)) { const t = j[k].ticker; if (UNIVERSE.includes(t)) m[normTitle(j[k].title)] = t; }
  await kvSet("sec_name_map", m);
  return (nameMap = m);
}
async function fromEdgar(): Promise<Raw[]> {
  const xml = await get("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&start=0&count=100&output=atom");
  const map = await secNameMap();
  const out: Raw[] = [];
  for (const i of rssItems(xml)) {
    const m = i.title.match(/^8-K\s*-\s*(.+?)\s*\(\d+\)/);
    if (!m) continue;
    const nm = normTitle(m[1]);
    const sym = Object.entries(map).find(([k]) => nm === k || nm.startsWith(k))?.[1];
    if (!sym) continue;
    out.push({ source: "sec-8k", title: `${m[1]} files Form 8-K`, url: i.url, body: i.body, date: i.date ? new Date(i.date) : new Date(), symbols: [sym] });
  }
  return out;
}

const SOURCES: { name: string; run: () => Promise<Raw[]> }[] = [
  { name: "alpaca", run: fromAlpaca },
  { name: "sec-8k", run: fromEdgar },
  { name: "prnewswire", run: () => fromRss("prnewswire", "https://www.prnewswire.com/rss/news-releases-list.rss") },
  { name: "fda", run: () => fromRss("fda", "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml") },
  { name: "fed", run: () => fromRss("fed", "https://www.federalreserve.gov/feeds/press_all.xml", true) },
];

/** Fetch every source independently; store clean items. Returns counts. */
export async function scanNews() {
  const stat: Record<string, any> = { read: 0, stored: 0, flagged: 0, stale: 0, dup: 0, roundup: 0 };
  const cutoff = Date.now() - FIXED.NEWS_MAX_AGE_HOURS * 3600e3;
  for (const s of SOURCES) {
    let items: Raw[] = [];
    try { items = await s.run(); stat[s.name] = items.length; } catch (e) { stat[s.name] = "error"; await logError("news:" + s.name, e); continue; }
    for (const it of items) {
      stat.read++;
      try {
        if (!it.url || !it.title) continue;
        const t = it.date.getTime();
        if (!isFinite(t) || t < cutoff) { stat.stale++; continue; }
        const id = nid(it.url);
        if (await q1("select 1 from pilot.news_items where id=$1", [id])) continue;
        const tn = normTitle(it.title);
        const dup = await q1<{ id: string }>("select id from pilot.news_items where fetched_at > now() - interval '48 hours' and regexp_replace(lower(title),'[^a-z0-9 ]','','g')=$1 limit 1", [tn]);
        const tier = tierOf(it.url);
        const publisher = publisherOf(it.url);
        const flag = injectionFlag(it.title + " " + it.body);
        let status = "new";
        if (it.contextOnly) status = "context";
        else if (dup) { status = "duplicate"; stat.dup++; }
        else if (flag) { status = "flagged"; stat.flagged++; }
        else if (sourceScore(it.url) === 0) status = "untrusted_source";
        else {
          if (it.symbols.length === 0) { const r = await resolveSymbols(it.title + " " + it.body); it.symbols = r.symbols; if (r.symbols.length) stat.resolved = (stat.resolved ?? 0) + 1; }
          if (it.symbols.length === 0) status = "no_symbol";
          else if (it.symbols.length > 5) { status = "roundup"; stat.roundup++; }
        }
        await q(
          `insert into pilot.news_items(id,source,publisher,tier,url,title,body,published_at,symbols,status,flag,dup_of)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) on conflict do nothing`,
          [id, it.source, publisher, tier, it.url, it.title, it.body, it.date, it.symbols, status, flag, dup?.id ?? null]
        );
        stat.stored++;
      } catch (e) { await logError("news:store", e); }
    }
  }
  return stat;
}

/** Does the link open? 401/403/429 count as "opens" only for Tier 1/2 hosts that block bots. */
export async function linkOpens(url: string, tier: number): Promise<boolean> {
  if (!/^https?:\/\//.test(url)) return false;
  for (const method of ["HEAD", "GET"]) {
    try {
      const r = await fetch(url, { method, redirect: "follow", headers: { "User-Agent": "Mozilla/5.0 (compatible; AnchorlineLinkCheck)" }, signal: AbortSignal.timeout(10000) });
      if (r.status < 400) return true;
      if ([401, 403, 429].includes(r.status) && tier > 0 && tier <= 2) return true;
      if (method === "GET" || r.status === 404 || r.status === 410) return false;
    } catch { if (method === "GET") return false; }
  }
  return false;
}
