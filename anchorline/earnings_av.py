"""Alpha Vantage EARNINGS (free tier ~25 calls/day): reported vs estimated EPS per quarter.
Resumable: stops cleanly at the daily limit; rerun next day to continue.

Usage: python -m anchorline.earnings_av  -> 07_earnings_expectations.csv
NOT available on free tier: consensus revenue, guidance history, point-in-time estimate revisions.
"""
import json
import os
import time

import pandas as pd
import requests

from .common import OUT, RAW, log_provenance


def main() -> None:
    key = os.environ["ALPHAVANTAGE_API_KEY"]
    syms = pd.read_csv(OUT / "01_stock_universe.csv").query("type == 'stock'")["symbol"].tolist()
    cache = RAW / "av_earnings"
    cache.mkdir(parents=True, exist_ok=True)
    limited = False
    for s in syms:
        f = cache / f"{s}.json"
        if f.exists():
            continue
        j = requests.get("https://www.alphavantage.co/query",
                         params={"function": "EARNINGS", "symbol": s, "apikey": key}, timeout=60).json()
        if "quarterlyEarnings" in j:
            f.write_text(json.dumps(j), encoding="utf-8"); print(f"{s}: {len(j['quarterlyEarnings'])} quarters")
        else:
            msg = j.get("Information") or j.get("Note") or str(j)[:100]
            # never print the provider message: it can echo the API key
            limited = any(w in msg.lower() for w in ("rate limit", "requests per day", "premium"))
            print(f"{s}: no data ({'daily rate limit reached' if limited else 'unexpected response'})")
            if limited:
                break
        time.sleep(1.1)
    rows = []
    for f in cache.glob("*.json"):
        j = json.loads(f.read_text(encoding="utf-8"))
        for q in j["quarterlyEarnings"]:
            rows.append({"symbol": f.stem, **q})
    df = pd.DataFrame(rows)
    for c in ("reportedEPS", "estimatedEPS", "surprise", "surprisePercentage"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")  # 'None' -> NaN, not zero
    df.to_csv(OUT / "07_earnings_expectations.csv", index=False)
    done = len(list(cache.glob("*.json")))
    log_provenance("07_earnings_expectations", "Alpha Vantage EARNINGS (free tier)",
                   {"rows": len(df), "symbols_done": done, "symbols_total": len(syms), "rate_limited": limited})
    print(f"{done}/{len(syms)} symbols done; rows: {len(df)}; rate limited: {limited}")


if __name__ == "__main__":
    main()
