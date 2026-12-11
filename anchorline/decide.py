"""Decision layer: expected-return estimation from PRIOR outcomes only, stage scores, matrices, actions."""
import numpy as np
import pandas as pd

from . import data, engine, sim
from . import features as F

SHRINK_K = 10.0
# Rubric weights (module-level so the Master Brain can override them without touching code; defaults = original spec)
EVENT_W = {"ev_impact": .30, "ev_surprise": .25, "ev_history": .25, "ev_persist": .10, "ev_market": .10}
BUY_W = {"news": .20, "invest": .25, "profit": .25, "riskadj": .20, "entry": .10}


def add_displacement(mat: pd.DataFrame) -> pd.DataFrame:
    """Opening displacement of the entry price vs the previous close (same price basis)."""
    disp = []
    dd = data.daily_by_symbol()
    for r in mat[["symbol", "entry_time", "entry_open", "source"]].itertuples(index=False):
        d = dd[r.symbol]
        i = data.asof_idx(d["date"], r.entry_time.tz_convert(data.ET).tz_localize(None).normalize())
        if i < 0:
            disp.append(np.nan); continue
        prev = d["c"][i] if r.source == "daily" else d["craw"][i]   # same price basis as the entry bar
        disp.append(r.entry_open / prev - 1)
    mat = mat.copy()
    mat["disp"] = disp
    return mat.rename(columns={"source": "source_bars"})   # avoid clash with the event `source` column


def outcome_stats(feats: pd.DataFrame, out: pd.DataFrame, min_n: int) -> pd.DataFrame:
    """For each candidate, statistics of SIMILAR events whose trades had already EXITED before the event time."""
    out = out.sort_values("exit_time")
    ex_t = out["exit_time"].values.astype("datetime64[ns]")
    keys = out[["source", "event_category", "event_subcategory"]].values
    net, mfe, mae, hold = out["net_return"].values, out["mfe"].values, out["mae"].values, out["hold_days"].values
    r1, r2, r3 = out["ret_day1"].values, out["ret_day2"].values, out["ret_day3"].values
    reason = out["exit_reason"].values
    gmean = {}
    rows = []
    for r in feats.itertuples():
        T = np.datetime64(r.event_time_utc.tz_convert(None), "ns")
        n_prior = int(np.searchsorted(ex_t, T, side="left"))
        sel, gname = None, "none"
        if n_prior:
            ks = keys[:n_prior]
            for gname_, mask in (("source+category+subcategory", (ks[:, 0] == r.source) & (ks[:, 1] == r.event_category) & (ks[:, 2] == r.event_subcategory)),
                                 ("source+category", (ks[:, 0] == r.source) & (ks[:, 1] == r.event_category)),
                                 ("source", ks[:, 0] == r.source)):
                if mask.sum() >= min_n:
                    sel, gname = mask, gname_
                    break
            gm = net[:n_prior][(ks[:, 0] == r.source)]
        if sel is None:
            rows.append({"hist_n": int(0 if not n_prior else (keys[:n_prior][:, 0] == r.source).sum()), "hist_group": "none",
                         "exp_net": np.nan}); continue
        x = net[:n_prior][sel]
        prior_mean = gm.mean() if len(gm) else 0.0
        e = (len(x) * x.mean() + SHRINK_K * prior_mean) / (len(x) + SHRINK_K)
        rows.append({"hist_n": int(len(x)), "hist_group": gname, "exp_net": float(e),
                     "p_loss": float((x < 0).mean()), "p_target": float((reason[:n_prior][sel] == "target").mean()),
                     "p_stop": float(np.isin(reason[:n_prior][sel], ["stop", "stop_gap", "trail"]).mean()),
                     "p_time": float((reason[:n_prior][sel] == "time").mean()),
                     "avg_mfe": float(np.nanmean(mfe[:n_prior][sel])), "avg_mae": float(np.nanmean(mae[:n_prior][sel])),
                     "median_hold_days": float(np.nanmedian(hold[:n_prior][sel])),
                     "exp_ret_1d": float(np.nanmean(r1[:n_prior][sel])), "exp_ret_2d": float(np.nanmean(r2[:n_prior][sel])),
                     "exp_ret_3d": float(np.nanmean(r3[:n_prior][sel]))})
    return pd.concat([feats.reset_index(drop=True), pd.DataFrame(rows)], axis=1)


def history_score(exp_net) -> float:
    """Historical-performance input (0-100). exp_net is a DECIMAL return after costs (0.001 = +0.10%). 50 + 33 x (return in percentage points):
    +0.10% -> 53.3, -0.10% -> 46.7. The 0-100 range is enforced by the clip (a return beyond about +/-1.5 pp saturates). Converted exactly once, here."""
    return float(np.clip(50 + exp_net * 100 * 33, 0, 100)) if np.isfinite(exp_net) else float("nan")


def effective_event_weights(parts: dict, W=None) -> dict:
    """Configured weights, and the weights actually in effect after dropping any missing input and re-normalising the rest proportionally."""
    W = W or EVENT_W
    present = {k: w for k, w in W.items() if parts.get(k) is not None and np.isfinite(parts[k])}
    tot = sum(present.values()) or 1.0
    return {"configured": dict(W), "effective": {k: round(w / tot, 4) for k, w in present.items()}, "missing": [k for k in W if k not in present]}


def score(df: pd.DataFrame, cfg: engine.Config) -> pd.DataFrame:
    df = df.copy()
    imp, sur, per = [], [], []
    for r in df.to_dict("records"):
        a, b, c = engine.impact_from_event(r)
        imp.append(a); sur.append(b); per.append(c)
    df["ev_impact"], df["ev_surprise"], df["ev_persist"] = imp, sur, per
    df["ev_history"] = df["exp_net"].apply(history_score)
    df["ev_market"] = 100 - df["risk_market"]
    W = EVENT_W
    num = sum(W[k] * df[k].fillna(0) for k in W)
    den = sum(W[k] * df[k].notna() for k in W)
    df["event_score"] = num / den
    df["company_band"] = df.company_score.apply(lambda x: engine.band(x if np.isfinite(x) else 0, cfg.company_bands))
    df["event_band"] = df.event_score.apply(lambda x: engine.band(x, cfg.event_bands))
    df["stage2_decision"] = [engine.stage2_matrix(a, b) for a, b in zip(df.company_band, df.event_band)]
    df["invest_score"] = 0.5 * df.company_score.fillna(0) + 0.5 * df.event_score
    df["profit_score"] = df.exp_net.apply(engine.map_profit)
    df["entry_quality"] = [engine.entry_quality(o, o / (1 + d)) if np.isfinite(d) else 0.0 for o, d in zip(df.entry_open, df.disp)]
    df["risk_static"] = (engine.F.W_RISK["volatility"] * df.risk_volatility + engine.F.W_RISK["liquidity"] * df.risk_liquidity
                         + engine.F.W_RISK["company"] * df.risk_company + engine.F.W_RISK["market"] * df.risk_market
                         + engine.F.W_RISK["execution"] * 10.0)
    return df


def final_rescore(r, port_risk: float, cfg: engine.Config):
    risk = r.risk_static + engine.F.W_RISK["portfolio"] * port_risk
    rclass = engine.risk_class(risk, cfg.risk_cuts)
    B = BUY_W
    buy = (B["news"] * r.news_score + B["invest"] * r.invest_score + B["profit"] * (r.profit_score if np.isfinite(r.profit_score) else 0)
           + B["riskadj"] * (100 - risk) + B["entry"] * r.entry_quality)
    if cfg.use_buy_matrix:
        action = engine.buy_action(buy, rclass if cfg.use_risk else "Low", cfg.buy_cuts)
    elif cfg.use_risk:      # risk filter only (no buy-score thresholds)
        action = "Reject" if rclass in ("Elevated", "High") else "Reduced" if rclass == "Moderate" else "Standard"
    else:                   # news-only / investment-only baselines: flat standard allocation
        action = "Standard"
    return risk, rclass, buy, action


def gates(df: pd.DataFrame, cfg: engine.Config) -> pd.DataFrame:
    """Static mandatory + stage gates -> reject_reason ('' means proceeds to portfolio checks)."""
    why = []
    for r in df.itertuples():
        w = ""
        if not (np.isfinite(r.price) and np.isfinite(r.adv_usd) and np.isfinite(r.atr_pct)):
            w = "required market data missing"
        elif r.price < 5:
            w = "price below $5"
        elif r.adv_usd < 10e6:
            w = "average daily dollar volume below $10M"
        elif r.news_score < cfg.news_cut:
            w = "news score below cutoff"
        elif np.isfinite(r.disp) and r.disp > .03:
            w = "excessive price movement before entry (gap > 3%)"
        elif cfg.use_company_gate and r.stage2_decision not in ("Priority candidate", "Standard candidate", "Candidate with additional checks"):
            w = f"investment matrix: {r.stage2_decision} (company {r.company_band}/event {r.event_band})"
        elif cfg.use_event_gate and not (np.isfinite(r.exp_net) and r.exp_net > 0):
            w = "non-positive or unavailable expected net return / inadequate historical evidence"
        why.append(w)
    df = df.copy()
    df["reject_reason"] = why
    return df


def build_candidates(feats: pd.DataFrame, mat: pd.DataFrame, cfg: engine.Config) -> pd.DataFrame:
    out = mat[(mat.entry_mode == cfg.entry_mode) & (mat.exit_strategy == cfg.exit_name) & (~mat.research_only)]
    out = out.merge(feats[["event_id", "source", "event_category", "event_subcategory", "event_time_utc"]], on="event_id")
    pos = feats[feats.sentiment == "positive"]
    pos = pos[pos.event_id.isin(out.event_id)]
    stats = outcome_stats(pos, out, cfg.min_hist_n)
    td = out.set_index("event_id")
    cols = ["entry_time", "exit_time", "entry_price", "entry_open", "net_return", "gross_return", "exit_reason", "mfe", "mae",
            "hold_days", "slippage_cost", "stop_pct", "target_pct", "ambiguous_bar", "ret_day1", "ret_day2", "ret_day3", "disp",
            "partial", "source_bars"]
    stats = stats.join(td[cols], on="event_id")
    stats = score(stats, cfg)
    return gates(stats, cfg)
