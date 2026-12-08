"""FRED/ALFRED macro data. Revised series are pulled with full vintage history (ALFRED) so each
observation carries the date it became known (`realtime_start`) -> no look-ahead from revisions.

Usage: python -m anchorline.macro   -> 09_macro_market_data.csv
"""
import os

import pandas as pd

from .common import OUT, get_json, log_provenance

URL = "https://api.stlouisfed.org/fred/series/observations"
VINTAGE = {"CPIAUCSL": "CPI", "UNRATE": "Unemployment", "PAYEMS": "Nonfarm payrolls",
           "GDPC1": "Real GDP", "PCEPI": "PCE price index"}       # revised -> need vintages
DAILY = {"VIXCLS": "VIX close", "DFF": "Fed funds effective", "DGS10": "10y Treasury",
         "DGS2": "2y Treasury", "T10Y2Y": "10y-2y spread"}        # not revised


def pull(series: str, vintages: bool) -> pd.DataFrame:
    p = {"series_id": series, "api_key": os.environ["FRED_API_KEY"], "file_type": "json",
         "observation_start": "2020-01-01"}
    if vintages:
        p.update(realtime_start="2020-01-01", realtime_end="9999-12-31")
    j = get_json(URL, p)
    df = pd.DataFrame(j.get("observations", []))
    if df.empty:
        return df
    df["value"] = pd.to_numeric(df["value"], errors="coerce")  # '.' -> NaN (missing, not zero)
    df.insert(0, "series_id", series)
    if not vintages:
        df["realtime_start"] = df["date"]  # unrevised: known on observation date (daily series)
    return df[["series_id", "date", "realtime_start", "value"]]


def main() -> None:
    parts, failed = [], []
    for sid, vint in [(k, True) for k in VINTAGE] + [(k, False) for k in DAILY]:
        try:
            d = pull(sid, vint)
            parts.append(d); print(f"{sid}: {len(d)} rows ({'ALFRED vintages' if vint else 'FRED'})")
        except Exception as e:
            failed.append(sid); print(f"{sid}: FAILED {type(e).__name__}")
    df = pd.concat(parts, ignore_index=True)
    df["description"] = df.series_id.map({**VINTAGE, **DAILY})
    df.to_csv(OUT / "09_macro_market_data.csv", index=False)
    log_provenance("09_macro_market_data", "FRED/ALFRED", {"rows": len(df), "failed": failed})
    print(f"09_macro_market_data: {len(df)} rows; failed: {failed}")


if __name__ == "__main__":
    main()
