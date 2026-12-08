"""SEC EDGAR: point-in-time fundamentals (XBRL companyfacts, each fact carries its `filed` date)
and earnings-release 8-K timestamps (Item 2.02, with acceptanceDateTime).

Usage: python -m anchorline.edgar     (resumable; <=10 req/s per SEC policy)
Outputs: 06_company_fundamentals.csv/.parquet, data/master/08_edgar_earnings_8k.csv
"""
import json
import os
import time

import pandas as pd

from .common import OUT, RAW, get_json, log_provenance

TAGS = {
    "Revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "NetIncome": ["NetIncomeLoss"],
    "EPS_Diluted": ["EarningsPerShareDiluted"],
    "OperatingIncome": ["OperatingIncomeLoss"],
    "OperatingCashFlow": ["NetCashProvidedByUsedInOperatingActivities"],
    "Capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "Cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "LongTermDebt": ["LongTermDebt", "LongTermDebtNoncurrent"],
    "Equity": ["StockholdersEquity"],
    "Assets": ["Assets"],
    "Liabilities": ["Liabilities"],
    "SharesOutstanding": ["EntityCommonStockSharesOutstanding", "WeightedAverageNumberOfDilutedSharesOutstanding"],
}


def headers() -> dict:
    ua = os.getenv("SEC_USER_AGENT")
    if not ua:
        raise SystemExit("SEC_USER_AGENT missing in .env")
    return {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}


def main() -> None:
    h = headers()
    syms = pd.read_csv(OUT / "01_stock_universe.csv").query("type == 'stock'")["symbol"].tolist()
    cik_map = {v["ticker"]: str(v["cik_str"]).zfill(10)
               for v in get_json("https://www.sec.gov/files/company_tickers.json", headers=h).values()}
    cache = RAW / "edgar"
    cache.mkdir(parents=True, exist_ok=True)
    facts, evts, no_cik = [], [], []
    for i, s in enumerate(syms, 1):
        cik = cik_map.get(s) or cik_map.get(s.replace(".", "-"))
        if not cik:
            no_cik.append(s); continue
        for kind, url in (("facts", f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"),
                          ("subs", f"https://data.sec.gov/submissions/CIK{cik}.json")):
            f = cache / f"{s}_{kind}.json"
            if not f.exists():
                try:
                    f.write_text(json.dumps(get_json(url, headers=h)), encoding="utf-8")
                except Exception as e:
                    print(f"{s} {kind}: FAILED {type(e).__name__}"); continue
                time.sleep(0.2)
        print(f"[{i}/{len(syms)}] {s}")
        ff, sf = cache / f"{s}_facts.json", cache / f"{s}_subs.json"
        if ff.exists():
            gaap = json.loads(ff.read_text(encoding="utf-8")).get("facts", {})
            for name, tags in TAGS.items():
                for tag in tags:
                    for ns in ("us-gaap", "dei"):
                        node = gaap.get(ns, {}).get(tag)
                        if not node:
                            continue
                        for unit, arr in node["units"].items():
                            for r in arr:
                                facts.append({"symbol": s, "cik": cik, "metric": name, "xbrl_tag": tag, "unit": unit,
                                              "period_start": r.get("start"), "period_end": r.get("end"),
                                              "fiscal_year": r.get("fy"), "fiscal_period": r.get("fp"),
                                              "form": r.get("form"), "filed": r.get("filed"),
                                              "accession": r.get("accn"), "value": r.get("val")})
        if sf.exists():
            rec = json.loads(sf.read_text(encoding="utf-8")).get("filings", {}).get("recent", {})
            for j, form in enumerate(rec.get("form", [])):
                if form == "8-K" and "2.02" in (rec["items"][j] or ""):
                    evts.append({"symbol": s, "cik": cik, "accession": rec["accessionNumber"][j],
                                 "filing_date": rec["filingDate"][j],
                                 "accepted_utc": rec["acceptanceDateTime"][j], "items": rec["items"][j]})
    df = pd.DataFrame(facts).drop_duplicates()
    df.to_parquet(OUT / "06_company_fundamentals.parquet", index=False)
    df.to_csv(OUT / "06_company_fundamentals.csv.gz", index=False, compression="gzip")
    ev = pd.DataFrame(evts).drop_duplicates()
    ev.to_csv(OUT / "08_edgar_earnings_8k.csv", index=False)
    log_provenance("06_company_fundamentals", "SEC EDGAR XBRL companyfacts (point-in-time via `filed`)",
                   {"rows": len(df), "symbols": df.symbol.nunique(), "no_cik": no_cik})
    log_provenance("08_edgar_earnings_8k", "SEC EDGAR submissions (8-K Item 2.02)", {"rows": len(ev)})
    print(f"fundamentals: {len(df)} rows / {df.symbol.nunique()} symbols; earnings 8-Ks: {len(ev)}; no CIK: {no_cik}")


if __name__ == "__main__":
    main()
