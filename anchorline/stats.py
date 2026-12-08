"""Statistics helpers: day-clustered bootstrap, Holm correction, performance metrics, chronological splits."""
import numpy as np
import pandas as pd

RNG = np.random.default_rng(12345)

SPLITS = {   # (train_end, val_end) exclusive boundaries per event source
    "earnings_8k": (pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2025-01-01", tz="UTC")),
    "news": (pd.Timestamp("2026-08-01", tz="UTC"), pd.Timestamp("2026-10-01", tz="UTC")),
}


def assign_split(df: pd.DataFrame) -> pd.Series:
    """train / validation / test by event time, PURGED: a trade whose exit crosses into the next split is dropped,
    so overlapping 3-day windows cannot leak across boundaries."""
    out = []
    for r in df.itertuples():
        a, b = SPLITS[r.source]
        t, x = r.event_time_utc, r.exit_time
        if t < a:
            out.append("train" if x < a else "purged")
        elif t < b:
            out.append("validation" if x < b else "purged")
        else:
            out.append("test")
    return pd.Series(out, index=df.index)


def cluster_boot(values: np.ndarray, clusters: np.ndarray, n: int = 2000):
    """Mean with day-clustered bootstrap CI and one-sided p (H0: mean <= 0)."""
    v = np.asarray(values, float)
    ok = np.isfinite(v)
    v, c = v[ok], np.asarray(clusters)[ok]
    if len(v) < 5:
        return {"n": len(v), "mean": float(v.mean()) if len(v) else np.nan, "ci_low": np.nan, "ci_high": np.nan, "p_gt0": np.nan}
    s = pd.DataFrame({"v": v, "c": c}).groupby("c")["v"].agg(["sum", "count"])
    S, N = s["sum"].values, s["count"].values
    idx = RNG.integers(0, len(S), size=(n, len(S)))
    means = S[idx].sum(1) / N[idx].sum(1)
    return {"n": len(v), "mean": float(v.mean()), "ci_low": float(np.percentile(means, 2.5)),
            "ci_high": float(np.percentile(means, 97.5)), "p_gt0": float((means <= 0).mean())}


def holm(pvals: list, alpha: float = .05) -> list:
    """Holm-Bonferroni: returns list of booleans (reject H0) in input order."""
    p = np.array([1.0 if not np.isfinite(x) else x for x in pvals])
    order = np.argsort(p)
    m = len(p)
    rej = np.zeros(m, bool)
    for rank, i in enumerate(order):
        if p[i] <= alpha / (m - rank):
            rej[i] = True
        else:
            break
    return rej.tolist()


def perf(net: np.ndarray, pnl: np.ndarray | None = None) -> dict:
    x = np.asarray(net, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return {"trades": 0}
    w, l = x[x > 0], x[x <= 0]
    d = {"trades": len(x), "win_rate": float((x > 0).mean()), "avg_win": float(w.mean()) if len(w) else np.nan,
         "avg_loss": float(l.mean()) if len(l) else np.nan, "avg_net_return": float(x.mean()),
         "median_net_return": float(np.median(x)),
         "profit_factor": float(w.sum() / -l.sum()) if len(l) and l.sum() < 0 else np.nan}
    if pnl is not None:
        d["total_dollar_pnl"] = float(np.nansum(pnl))
    return d


def max_drawdown(equity: pd.Series) -> float:
    if equity is None or len(equity) == 0:
        return np.nan
    peak = equity.cummax()
    return float(((equity - peak) / peak).min())


def sharpe(equity: pd.Series, min_days: int = 60):
    """Annualised Sharpe from daily equity changes; returns NaN when the sample is too short to be meaningful."""
    if equity is None or len(equity) < min_days:
        return np.nan
    r = equity.pct_change().dropna()
    return float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else np.nan
