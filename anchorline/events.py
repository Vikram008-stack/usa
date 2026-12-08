"""Build the unified event table: news events (2026) + earnings-release events (EDGAR 8-K 2.02 + Alpha Vantage EPS)."""
import numpy as np
import pandas as pd

from . import data
from .common import OUT, log_provenance

EPS_FLOOR = 0.10  # denominator floor for near-zero expectations


def earnings_events() -> pd.DataFrame:
    k8 = pd.read_csv(OUT / "08_edgar_earnings_8k.csv")
    k8["accepted"] = pd.to_datetime(k8["accepted_utc"], utc=True)
    k8 = k8[k8.accepted >= "2021-03-01"]
    av = pd.read_csv(OUT / "07_earnings_expectations.csv", parse_dates=["reportedDate", "fiscalDateEnding"])
    if av.empty:
        return pd.DataFrame()
    av = av.dropna(subset=["reportedEPS", "estimatedEPS"]).sort_values(["symbol", "fiscalDateEnding"])
    prior = av.set_index(["symbol", "fiscalDateEnding"])["reportedEPS"]
    rows = []
    u = data.universe().set_index("symbol")
    for r in k8.itertuples():
        a = av[(av.symbol == r.symbol) & ((av.reportedDate - pd.Timestamp(r.filing_date)).abs() <= pd.Timedelta(days=3))]
        if a.empty:
            continue
        a = a.iloc[(a.reportedDate - pd.Timestamp(r.filing_date)).abs().argsort().iloc[0]]
        est, act = a.estimatedEPS, a.reportedEPS
        surprise = (act - est) / max(abs(est), EPS_FLOOR)
        py = av[(av.symbol == r.symbol) & ((a.fiscalDateEnding - av.fiscalDateEnding).dt.days.between(350, 380))]
        yoy = np.nan
        if len(py):
            p = py.iloc[0].reportedEPS
            yoy = (act - p) / max(abs(p), EPS_FLOOR)
        sent = "positive" if surprise >= .05 else "negative" if surprise <= -.05 else "neutral"
        if sent == "positive" and np.isfinite(yoy) and yoy < 0 or sent == "negative" and np.isfinite(yoy) and yoy > 0:
            sent = "mixed"
        rows.append({"event_id": f"EPS-{r.accession}", "source": "earnings_8k", "symbol": r.symbol,
                     "sector": u.loc[r.symbol, "sector"], "sector_etf": u.loc[r.symbol, "sector_etf"],
                     "event_time_utc": r.accepted, "event_category": "A", "event_subcategory": "Earnings surprise",
                     "sentiment": sent, "news_score": 96.0, "headline": f"{r.symbol} earnings release (8-K 2.02)",
                     "eps_actual": act, "eps_estimate": est, "eps_surprise": surprise, "eps_yoy_av": yoy,
                     "near_zero_estimate": abs(est) < EPS_FLOOR, "mandatory_rejection": ""})
    return pd.DataFrame(rows)


def news_events() -> pd.DataFrame:
    n = pd.read_parquet(OUT / "05_classified_news.parquet")
    u = data.universe().set_index("symbol")
    n = n[n.event_category.isin(list("ABCDE"))].copy()
    n["event_time_utc"] = pd.to_datetime(n.published_at_utc, utc=True)
    n["event_id"] = "NEWS-" + n.news_article_id.astype(str)
    n["source"] = "news"
    n["sector"] = n.symbol.map(u["sector"]); n["sector_etf"] = n.symbol.map(u["sector_etf"])
    cols = ["event_id", "source", "symbol", "sector", "sector_etf", "event_time_utc", "event_category", "event_subcategory",
            "sentiment", "news_score", "headline", "deal_value_usd", "deal_to_revenue_ratio", "mandatory_rejection",
            "duplicate_event_id"]
    return n[cols]


def build() -> pd.DataFrame:
    e, n = earnings_events(), news_events()
    # a news article about an earnings release already covered by an 8-K event is the same event
    if len(e):
        e_days = e.assign(day=e.event_time_utc.dt.tz_convert(data.ET).dt.date).groupby("symbol")["day"].apply(set).to_dict()
        n_day = n.event_time_utc.dt.tz_convert(data.ET).dt.date
        dupe = [(r.event_category == "A") and (n_day.iloc[i] in e_days.get(r.symbol, set())) for i, r in enumerate(n.itertuples())]
        n.loc[dupe, "mandatory_rejection"] = n.loc[dupe, "mandatory_rejection"].apply(
            lambda x: (x + "; " if x else "") + "duplicate of 8-K earnings event")
    ev = pd.concat([e, n], ignore_index=True)
    ev = ev.sort_values("event_time_utc").reset_index(drop=True)
    # contradictory material news: a negative A-D event on the same symbol within the previous 24h
    neg = ev[(ev.sentiment == "negative") & ev.event_category.isin(list("ABCD")) & (ev.mandatory_rejection == "")]
    nt = neg.groupby("symbol")["event_time_utc"].apply(lambda s: s.values).to_dict()
    flag, cnt5 = [], []
    for r in ev.itertuples():
        ts = nt.get(r.symbol, np.array([], dtype="datetime64[ns]"))
        t = np.datetime64(r.event_time_utc.tz_convert(None))
        prior = ts[(ts < t)]
        flag.append(bool(((t - prior) <= np.timedelta64(24, "h")).any()) if len(prior) else False)
        cnt5.append(int(((t - prior) <= np.timedelta64(5, "D")).sum()) if len(prior) else 0)
    ev["contradictory_news_24h"] = flag
    ev["neg_news_5d"] = cnt5
    ev.to_parquet(OUT / "_events.parquet", index=False)
    log_provenance("_events", "anchorline.events", {"rows": len(ev)})
    return ev


if __name__ == "__main__":
    ev = build()
    print(ev.groupby(["source", "sentiment"]).size().to_string())
    print(ev[ev.source == "earnings_8k"].event_time_utc.dt.year.value_counts().sort_index().to_string())
