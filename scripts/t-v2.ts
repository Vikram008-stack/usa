import { sourceScore, freshnessScore, firstTradable, marketScore, opportunityScore, band, riskScore, riskClass, allocation, rankScore, smoothTrust } from "../lib/score";
import { verifySymbol, resolveSymbols } from "../lib/universe";
import { quoteInText } from "../lib/safety";
import { pool } from "../lib/db";
(async () => {
  console.log("source:", [["https://www.sec.gov/x","SEC"],["https://investors.acme.com/x","IR"],["https://www.prnewswire.com/x","wire"],["https://www.reuters.com/x","agency"],["https://www.cnbc.com/x","pub"],["https://www.marketscreener.com/x","aggr"],["https://blog.example.com","?"]].map(([u,l])=>l+"="+sourceScore(u)).join(" "));
  console.log("fresh:", [10,60,180,400,600,1000,1500].map(m=>m+"m="+freshnessScore(m)).join(" "));
  console.log("firstTradable Tue 22:00 ET news ->", firstTradable(new Date("2026-12-16T03:00:00Z")).toISOString(), "| Fri 18:00 ET ->", firstTradable(new Date("2026-12-18T23:00:00Z")).toISOString(), "| in-session stays ->", firstTradable(new Date("2026-12-16T16:00:00Z")).toISOString());
  const mk = marketScore({ stockRet: 1.2, benchRet: 0.2, relVol: 1.6, sigma5m: 0.15 });
  const comps = { importance: 70, source: 90, confidence: 75, relevance: 100, market: mk.score, freshness: 90 };
  const sc = opportunityScore(comps); console.log("market:", mk, "opp:", sc.toFixed(1), band(sc));
  const rk = riskScore({ dailyVolPct: 1.4, spreadPct: 0.05, advUsd: 300e6, category: "A", confidence: 0.75, spyDayPct: 0.2, sectorExposurePct: 0, grossExposurePct: 10, quoteAgeS: 20, minutesToClose: 300, jumpPct: 1 });
  console.log("risk:", rk.score.toFixed(1), riskClass(rk.score), "alloc:", allocation(band(sc), riskClass(rk.score)), "| matrix:", allocation("strong","moderate"), allocation("standard","elevated"), allocation("limited","high"));
  console.log("rank:", rankScore(sc, rk.score, 0.5).toFixed(1), "| trust:", [[0,0],[3,5],[7,10],[2,10]].map(([w,n])=>smoothTrust(w,n).toFixed(4)).join(" "));
  console.log("quote norm:", quoteInText("net sales rose 12% to $4.1 billion in the quarter", "Net sales rose 12% to $4.1 billion in the quarter, the company said."), quoteInText("Net sales — rose 12%, to $4.1 billion in the quarter", "Net sales rose 12% to $4.1 billion in the quarter"), quoteInText("revenue doubled to a record $9 billion this year", "Net sales rose 12%"));
  for (const s of ["AAPL", "COLD", "EGNETY", "ATD", "RWA", "F", "PENNY"]) console.log("verify", s, JSON.stringify(await verifySymbol(s)));
  console.log("resolve:", await resolveSymbols("Americold Selected by Little Caesars for Integrated Supply Chain"), await resolveSymbols("Acme Therapeutics (NASDAQ: ACME) announces results"), await resolveSymbols("Microsoft Corporation announces new Azure region"), await resolveSymbols("Historic port city Quanzhou continues openness"));
  await pool().end();
})().catch((e) => { console.log("ERR", e.message); process.exit(1); });
