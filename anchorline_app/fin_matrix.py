"""Category A: the complete 4x4x4x4 = 256 combination matrix (EPS, revenue, operating margin, guidance).

Outcomes per parameter: positive / neutral / negative / unavailable. History comes ONLY from real earnings events where
the parameters were observable; combinations with no observations carry NaN statistics (never fabricated).
In the current data only the EPS surprise is observable (revenue/margin/guidance expectations are not available on free
sources), so only combinations with the other three 'unavailable' can have history.
"""
import itertools

import numpy as np
import pandas as pd

from anchorline.common import OUT

OUTCOMES = ["positive", "neutral", "negative", "unavailable"]
W = {"eps": 0.35, "revenue": 0.25, "margin": 0.15, "guidance": 0.25}
THRESH = {"eps": "+/-5% vs estimate", "revenue": "+/-2% vs estimate", "margin": "+/-1 percentage point QoQ", "guidance": "+/-3% revision"}


def _history() -> pd.DataFrame:
    try:
        ev = pd.read_parquet(OUT / "_events.parquet")
        mat = pd.read_parquet(OUT / "_sim_matrix.parquet")
    except Exception:
        return pd.DataFrame()
    e = ev[(ev.source == "earnings_8k")][["event_id", "eps_surprise"]].dropna()
    m = mat[(mat.exit_strategy == "TIME3") & (mat.entry_mode == "first")].merge(e, on="event_id")
    m["eps"] = np.where(m.eps_surprise >= .05, "positive", np.where(m.eps_surprise <= -.05, "negative", "neutral"))
    return m


def _interp(eps, rev, mar, gui):
    parts = {"EPS": eps, "revenue": rev, "operating margin": mar, "guidance": gui}
    return "; ".join(f"{k} {v}" for k, v in parts.items())


def build() -> pd.DataFrame:
    h = _history()
    stats = {}
    if len(h):
        for o, g in h.groupby("eps"):
            x = g.net_return.values
            stats[o] = (len(x), float(x.mean()), float((x > 0).mean()))
    rows = []
    for eps, rev, mar, gui in itertools.product(OUTCOMES, repeat=4):
        vals = {"eps": eps, "revenue": rev, "margin": mar, "guidance": gui}
        avail = {k: v for k, v in vals.items() if v != "unavailable"}
        pos = [k for k, v in avail.items() if v == "positive"]
        neg = [k for k, v in avail.items() if v == "negative"]
        direction = ("unknown" if not avail else "mixed" if pos and neg else "positive" if pos else "negative" if neg else "neutral")
        materiality = round(sum(W[k] for k in pos + neg), 2)
        completeness = len(avail) / 4
        observable = (rev == "unavailable" and mar == "unavailable" and gui == "unavailable" and eps != "unavailable")
        n, mean, pp = stats.get(eps, (0, np.nan, np.nan)) if observable else (0, np.nan, np.nan)
        conf = "none" if n == 0 else "low (n<30)" if n < 30 else "moderate (30-100)" if n < 100 else "adequate (>100)"
        if completeness < 0.5:
            decision = "insufficient data: fewer than 2 of 4 parameters available"
        elif n == 0:
            decision = "no historical observations: insufficient evidence, do not trade on this combination"
        elif n < 30:
            decision = "insufficient evidence: fewer than 30 historical observations"
        elif mean <= 0:
            decision = "reject: non-positive historical expectancy"
        else:
            decision = "pass to Stage 2 (positive historical expectancy; still subject to all later stages)"
        rows.append({"eps": eps, "revenue": rev, "margin": mar, "guidance": gui, "interpretation": _interp(eps, rev, mar, gui),
                     "direction": direction, "materiality": materiality, "historical_n": n, "avg_historical_return": mean,
                     "probability_positive": pp, "data_completeness": completeness, "sample_size_tier": conf, "decision": decision})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    m = build()
    m.to_csv(OUT / "A_financial_results_256_matrix.csv", index=False)
    print(len(m), (m.historical_n > 0).sum(), "combinations with history")
