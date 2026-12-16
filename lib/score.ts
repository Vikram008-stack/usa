// Pure scoring functions for ANCHORLINE_V2_OPPORTUNITY. No I/O: usable in live engine and in replay.
import { V2 } from "./rubric";
import { hostOf } from "./news";

const clamp = (x: number, lo = 0, hi = 100) => Math.min(hi, Math.max(lo, x));

/** Source credibility from the verified link identity (0-100). */
export function sourceScore(url: string): number {
  const h = hostOf(url);
  const is = (...d: string[]) => d.some((x) => h === x || h.endsWith("." + x));
  if (is("sec.gov", "fda.gov", "federalreserve.gov", "treasury.gov", "bls.gov", "ftc.gov", "justice.gov")) return 100;
  if (/^(ir|investors?|investor-relations)\./.test(h)) return 95;
  if (is("prnewswire.com", "businesswire.com", "globenewswire.com", "accessnewswire.com", "accesswire.com")) return 90;
  if (is("reuters.com", "apnews.com", "bloomberg.com", "dowjones.com")) return 85;
  if (is("wsj.com", "cnbc.com", "ft.com", "barrons.com", "marketwatch.com", "nytimes.com", "washingtonpost.com", "economist.com")) return 75;
  if (is("fiercebiotech.com", "fiercepharma.com", "statnews.com", "biopharmadive.com", "techcrunch.com", "theverge.com", "spglobal.com", "utilitydive.com", "mining.com")) return 70;
  if (is("benzinga.com", "seekingalpha.com", "fool.com", "investing.com", "yahoo.com", "thestreet.com", "zacks.com", "tipranks.com", "investorplace.com", "marketscreener.com", "stocktwits.com", "insidermonkey.com", "morningstar.com")) return 50;
  return 0;
}
/** Aggregator-level (needs independent confirmation before purchase). */
export const needsConfirmation = (s: number) => s > 0 && s <= 50;

/** First moment regular-session trading was possible after publication (overnight news evaluated from the next open). */
export function firstTradable(pub: Date, sessionDays?: Set<string>): Date {
  const fmt = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(d);
  const mins = (d: Date) => { const p = new Intl.DateTimeFormat("en-GB", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(d); return +p.find((x) => x.type === "hour")!.value * 60 + +p.find((x) => x.type === "minute")!.value; };
  const isDay = (d: Date) => { const wd = new Date(fmt(d) + "T12:00:00Z").getUTCDay(); return wd >= 1 && wd <= 5 && (!sessionDays || sessionDays.has(fmt(d))); };
  let t = new Date(pub);
  for (let i = 0; i < 12; i++) {
    const m = mins(t);
    if (isDay(t) && m >= 570 && m < 960) return t;                 // already inside a session
    if (isDay(t) && m < 570) { t = new Date(t.getTime() + (570 - m) * 60000); return t; } // pre-open same day
    t = new Date(t.getTime() + (24 * 60 - m) * 60000 + 1000);       // roll to next calendar day 00:00 ET, retry
  }
  return pub;
}
/** Freshness 0-100 by age (minutes) since first tradable moment; >24h expired (returns 0). */
export function freshnessScore(ageMin: number): number {
  if (ageMin < 0) return 100;
  if (ageMin <= 30) return 100; if (ageMin <= 120) return 90; if (ageMin <= 240) return 80;
  if (ageMin <= 480) return 65; if (ageMin <= 720) return 50; if (ageMin <= 1440) return 35; return 0;
}

export type MarketInputs = { stockRet: number; benchRet: number; relVol: number; sigma5m: number }; // returns in %, relVol ratio, sigma in % per 5m bar
/** Market confirmation 0-100. Normalisations (documented):
 *  relperf  = clamp(50 + 25*(stockRet - benchRet))        (+2% excess -> 100, -2% -> 0)
 *  relvol   = clamp((relVol - 0.5)/(2.0 - 0.5) * 100)     (0.5x -> 0, 2.0x -> 100)
 *  stability= clamp(100 - sigma5m/0.6*100)                (0% -> 100, >=0.6% per 5m bar -> 0) */
export function marketScore(m: MarketInputs) {
  const relperf = clamp(50 + 25 * (m.stockRet - m.benchRet));
  const relvol = clamp(((m.relVol - 0.5) / 1.5) * 100);
  const stability = clamp(100 - (m.sigma5m / 0.6) * 100);
  const w = V2.market_weights;
  return { relperf, relvol, stability, score: w.relperf * relperf + w.relvol * relvol + w.stability * stability };
}

export type Comp = { importance: number; source: number; confidence: number; relevance: number; market: number; freshness: number };
export function opportunityScore(c: Comp) {
  const w = V2.weights;
  return w.importance * c.importance + w.source * c.source + w.confidence * c.confidence + w.relevance * c.relevance + w.market * c.market + w.freshness * c.freshness;
}
export function band(score: number): "strong" | "standard" | "limited" | "watch" | "skip" {
  const b = V2.bands;
  return score >= b.strong ? "strong" : score >= b.standard ? "standard" : score >= b.limited ? "limited" : score >= b.watch ? "watch" : "skip";
}

export type RiskInputs = { dailyVolPct: number; spreadPct: number; advUsd: number; category: string; confidence: number; spyDayPct: number; sectorExposurePct: number; grossExposurePct: number; quoteAgeS: number; minutesToClose: number; jumpPct: number };
/** Risk 0-100 (higher = riskier). Normalisations:
 *  volatility    = clamp((dailyVolPct - 0.5)/(4 - 0.5)*100)
 *  liquidity     = avg( clamp(spread/0.4*100), clamp((log10(500e6) - log10(adv))/(log10(500e6)-log10(10e6))*100) )
 *  company       = category base (results 55, regulatory 60, contracts/product/partnership 40, capital 30, macro 50, other 45) + (1-conf)*50, clamp
 *  market/sector = clamp(50 - 25*spyDayPct) (SPY -2% -> 100, +2% -> 0) blended 70/30 with sector exposure/25*100
 *  concentration = clamp(0.6*sectorExposure/25*100 + 0.4*grossExposure/80*100)
 *  execution     = clamp(max(quoteAgeS/180, spread/0.4, jump/5, 1 - minutesToClose/30 clipped)*100) */
export function riskScore(r: RiskInputs) {
  const volatility = clamp(((r.dailyVolPct - 0.5) / 3.5) * 100);
  const liqSpread = clamp((r.spreadPct / 0.4) * 100);
  const lo = Math.log10(10e6), hi = Math.log10(500e6);
  const liqAdv = clamp(((hi - Math.log10(Math.max(1, r.advUsd))) / (hi - lo)) * 100);
  const liquidity = (liqSpread + liqAdv) / 2;
  const base: Record<string, number> = { A: 55, B: 40, C: 40, D: 60, E: 50, F: 30, G: 45 };
  const company = clamp((base[r.category] ?? 45) + (1 - r.confidence) * 50);
  const market = clamp(0.7 * clamp(50 - 25 * r.spyDayPct) + 0.3 * clamp((r.sectorExposurePct / 25) * 100));
  const concentration = clamp(0.6 * (r.sectorExposurePct / 25) * 100 + 0.4 * (r.grossExposurePct / 80) * 100);
  const closeRisk = r.minutesToClose >= 30 ? 0 : 1 - r.minutesToClose / 30;
  const execution = clamp(Math.max(r.quoteAgeS / 180, r.spreadPct / 0.4, r.jumpPct / 5, closeRisk) * 100);
  const w = V2.risk_weights;
  const score = w.volatility * volatility + w.liquidity * liquidity + w.company * company + w.market * market + w.concentration * concentration + w.execution * execution;
  return { volatility, liquidity, company, market, concentration, execution, score };
}
export function riskClass(s: number): "low" | "moderate" | "elevated" | "high" {
  const b = V2.risk_bands; return s <= b.low ? "low" : s <= b.moderate ? "moderate" : s <= b.elevated ? "elevated" : "high";
}
/** Allocation matrix: returns fraction of portfolio, "watch" or "reject". */
export function allocation(opp: string, risk: string): number | "watch" | "reject" {
  if (risk === "high") return "reject";
  if (risk === "elevated") return "watch";
  const row = V2.alloc[opp]; if (!row) return "reject";
  return row[risk] ?? "reject";
}
export function rankScore(opp: number, risk: number, publisherTrust: number) {
  const r = V2.rank; return r.score * opp + r.inv_risk * (100 - risk) + r.publisher * clamp(publisherTrust * 100);
}
/** Smoothed publisher trust: (5 + wins) / (10 + closed). */
export const smoothTrust = (wins: number, closed: number) => (5 + wins) / (10 + closed);
