"""Data access layer: daily + minute bars as numpy arrays per symbol, calendars, macro as-of lookups."""
from functools import lru_cache

import numpy as np
import pandas as pd

from .common import OUT, RAW

ET = "America/New_York"


@lru_cache(maxsize=1)
def universe() -> pd.DataFrame:
    return pd.read_csv(OUT / "01_stock_universe.csv")


@lru_cache(maxsize=1)
def daily_all() -> pd.DataFrame:
    d = pd.read_parquet(OUT / "02_historical_daily_prices.parquet")
    d["ts"] = pd.to_datetime(d["timestamp"], utc=True)
    # Alpaca daily bars are stamped 04:00/05:00 UTC; the session date is the ET calendar date
    d["date"] = d["ts"].dt.tz_convert(ET).dt.tz_localize(None).dt.normalize()
    return d.sort_values(["symbol", "date"]).reset_index(drop=True)


@lru_cache(maxsize=1)
def daily_by_symbol() -> dict:
    out = {}
    for s, g in daily_all().groupby("symbol"):
        g = g.reset_index(drop=True)
        out[s] = {"date": g["date"].values, "o": g["open"].values, "h": g["high"].values, "l": g["low"].values,
                  "c": g["close"].values, "v": g["volume_raw"].fillna(g["volume"]).values,
                  "craw": g["close_raw"].fillna(g["close"]).values}
    return out


@lru_cache(maxsize=1)
def trading_days() -> pd.DatetimeIndex:
    return pd.DatetimeIndex(daily_by_symbol()["SPY"]["date"])


@lru_cache(maxsize=1)
def minute_by_symbol() -> dict:
    f = OUT / "03_historical_minute_prices.parquet"
    if not f.exists():
        return {}
    m = pd.read_parquet(f, columns=["symbol", "timestamp", "open", "high", "low", "close", "volume"])
    m["ts"] = pd.to_datetime(m["timestamp"], utc=True)
    et = m["ts"].dt.tz_convert(ET)
    m["mod"] = (et.dt.hour * 60 + et.dt.minute).astype("int16")
    m["sess"] = et.dt.tz_localize(None).dt.normalize()
    m = m[(m["mod"] >= 570) & (m["mod"] < 960)]  # regular trading hours only
    out = {}
    for s, g in m.sort_values(["symbol", "ts"]).groupby("symbol"):
        out[s] = {"t": g["ts"].values.astype("datetime64[ns]").astype("int64"), "o": g["open"].values,
                  "h": g["high"].values, "l": g["low"].values, "c": g["close"].values,
                  "v": g["volume"].values, "mod": g["mod"].values, "sess": g["sess"].values.astype("datetime64[D]")}
    return out


@lru_cache(maxsize=1)
def macro_daily() -> pd.DataFrame:
    """Unrevised daily series (known same day) pivoted by date: VIXCLS, DGS10, ..."""
    m = pd.read_csv(OUT / "09_macro_market_data.csv", parse_dates=["date"])
    m = m[m.series_id.isin(["VIXCLS", "DFF", "DGS10", "DGS2", "T10Y2Y"])]
    return m.pivot_table(index="date", columns="series_id", values="value").sort_index()


def asof_idx(dates: np.ndarray, d) -> int:
    """Index of last bar with date strictly BEFORE d (i.e., information known at d's open)."""
    return int(np.searchsorted(dates, np.datetime64(pd.Timestamp(d).normalize()), side="left")) - 1
