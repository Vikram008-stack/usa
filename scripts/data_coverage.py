"""Data coverage + latency dashboard source. Reports what is present, how fresh it is, and publication->ingestion delay. Never fabricates a missing feed."""
import json, sys
from pathlib import Path
import pandas as pd
from dotenv import load_dotenv
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); load_dotenv(ROOT / ".env")
from anchorline_app import store  # noqa: E402

M = ROOT / "data" / "master"
out = {"generated_at": pd.Timestamp.now("UTC").isoformat()}
d = pd.read_parquet(M / "02_historical_daily_prices.parquet", columns=["symbol", "timestamp"])
out["daily_bars"] = {"symbols": int(d.symbol.nunique()), "last_bar": str(d.timestamp.max()), "stale_symbols_gt_3d": int((d.groupby("symbol").timestamp.max() < pd.Timestamp.now("UTC") - pd.Timedelta(days=3)).sum())}
n = pd.read_parquet(M / "04_historical_news.parquet", columns=["published_at_utc"])
out["historical_news"] = {"rows": int(len(n)), "last": str(pd.to_datetime(n.published_at_utc, utc=True).max())}
for f, k in (("06_company_fundamentals.parquet", "fundamentals"),):
    out[k] = {"rows": int(len(pd.read_parquet(M / f)))}
for f, k in (("07_earnings_expectations.csv", "earnings_expectations"), ("08_edgar_earnings_8k.csv", "sec_8k"), ("09_macro_market_data.csv", "macro_fred")):
    x = pd.read_csv(M / f); dc = next((c for c in x.columns if "date" in c.lower() or "time" in c.lower()), None)
    out[k] = {"rows": int(len(x)), "last": str(pd.to_datetime(x[dc], utc=True, errors="coerce").max()) if dc else None}
r = pd.DataFrame(store.q("SELECT published_at, received_at FROM news_events WHERE received_at IS NOT NULL ORDER BY received_at DESC LIMIT 500")) if True else None
try:
    pa, ra = pd.to_datetime(r.published_at, utc=True), pd.to_datetime(r.received_at, utc=True)
    lat = (ra - pa).dt.total_seconds()
    out["live_news_latency_sec"] = {"n": int(len(lat)), "median": float(lat.median()), "p90": float(lat.quantile(.9)), "max": float(lat.max()), "newest_received": str(ra.max())}
except Exception as e:
    out["live_news_latency_sec"] = {"error": str(e)}
out["not_implemented"] = ["automated daily-bar refresh job", "intraday relative volume in live path", "historical bid-ask (IEX free feed has no historical quotes)", "corporate-action feed", "additional official news sources"]
(ROOT / "reports").mkdir(exist_ok=True)
(ROOT / "reports" / "data_coverage.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str))
