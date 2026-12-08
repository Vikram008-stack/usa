"""Backtest, strategy comparison, rubric validation, threshold search. Outputs files 10-19 (+ trade matrix).

Run: python -m anchorline.validate
"""
import time
from dataclasses import replace

import numpy as np
import pandas as pd
from scipy import stats as sps

from . import data, decide, engine, features as F, sim
from .common import OUT, log_provenance
from .stats import SPLITS, assign_split, cluster_boot, holm, max_drawdown, perf, sharpe


def load():
    feats = pd.read_parquet(OUT / "_cands_features.parquet")
    mat = pd.read_parquet(OUT / "_sim_matrix.parquet")
    mat = decide.add_displacement(mat)
    feats["regime"] = feats.apply(lambda r: _regime(r), axis=1)
    return feats, mat


def _regime(r):
    v = r["vix"]
    return f"{'calm' if v < 20 else 'elevated' if v < 30 else 'stress'}-vol / SPY20d {'up' if r['spy_ret20'] > 0 else 'down'}"


def spy_return(entry_time, exit_time) -> float:
    d = data.daily_by_symbol()["SPY"]
    e = entry_time.tz_convert(data.ET).tz_localize(None).normalize()
    x = exit_time.tz_convert(data.ET).tz_localize(None).normalize()
    i = int(np.searchsorted(d["date"], np.datetime64(e), side="left"))
    j = int(np.searchsorted(d["date"], np.datetime64(x), side="left"))
    if i >= len(d["date"]) or j >= len(d["date"]):
        return np.nan
    return d["c"][j] / d["o"][i] - 1


def run_config(feats, mat, cfg: engine.Config):
    c = decide.build_candidates(feats, mat, cfg)
    ok = c[c.reject_reason == ""].copy()
    res = engine.run_portfolio(ok, cfg, lambda r, pr: decide.final_rescore(r, pr, cfg))
    return c, res


# ---------------------------------------------------------------------------------------------
def entry_exit_grid(feats, mat):
    """Stage 4/5 validation: every (source, entry mode, exit strategy) on baseline-eligible positive candidates."""
    pos = mat[(~mat.research_only)].merge(feats[["event_id", "source", "event_time_utc", "news_score", "sector"]], on="event_id")
    pos = pos[pos.news_score >= 65]            # Standard/Priority news only; no stage-2/3 filters (pure entry/exit test)
    pos["split"] = assign_split(pos)
    pos["day"] = pos.event_time_utc.dt.tz_convert(data.ET).dt.date
    rows = []
    for (src, em, xs), g in pos.groupby(["source", "entry_mode", "exit_strategy"]):
        for sp in ("train", "validation", "test", "all"):
            h = g if sp == "all" else g[g.split == sp]
            if sp == "all":
                h = g[g.split != "purged"]
            b = cluster_boot(h.net_return.values, h.day.values)
            p = perf(h.net_return.values)
            rows.append({"source": src, "entry_mode": em, "exit_strategy": xs, "split": sp, **p,
                         "ci_low": b["ci_low"], "ci_high": b["ci_high"], "p_mean_gt0": b["p_gt0"],
                         "stop_freq": float(h.exit_reason.isin(["stop", "stop_gap", "trail"]).mean()),
                         "target_freq": float((h.exit_reason == "target").mean()),
                         "time_exit_freq": float((h.exit_reason == "time").mean()),
                         "ambiguous_bar_freq": float(h.ambiguous_bar.mean()),
                         "avg_mfe": float(h.mfe.mean()), "avg_mae": float(h.mae.mean()),
                         "capture_ratio": float(h.net_return.mean() / h.mfe.mean()) if h.mfe.mean() > 0 else np.nan})
    return pd.DataFrame(rows), pos


def select_config(grid: pd.DataFrame, source: str, min_n=40):
    """Choose (entry, exit) on TRAIN, confirm on VALIDATION with Holm correction across all combos tried."""
    g = grid[(grid.source == source)]
    tr = g[g.split == "train"].set_index(["entry_mode", "exit_strategy"])
    va = g[g.split == "validation"].set_index(["entry_mode", "exit_strategy"])
    te = g[g.split == "test"].set_index(["entry_mode", "exit_strategy"])
    cand = tr[(tr.trades >= min_n) & (tr.avg_net_return > 0)].sort_values("avg_net_return", ascending=False)
    pv = va.loc[va.index.isin(tr.index), "p_mean_gt0"]
    rej = dict(zip(pv.index, holm(pv.tolist())))
    n_tried = len(tr)
    sel = None
    for k in cand.index:
        if k in va.index and va.loc[k, "avg_net_return"] > 0 and va.loc[k, "trades"] >= min_n:
            sel = k; break
    out = {"source": source, "combos_tried": n_tried, "selected_on_train_confirmed_on_validation": sel}
    if sel is not None:
        out.update({"train_mean": cand.loc[sel, "avg_net_return"], "val_mean": va.loc[sel, "avg_net_return"],
                    "val_p": va.loc[sel, "p_mean_gt0"], "val_survives_holm": rej.get(sel, False),
                    "test_trades": te.loc[sel, "trades"] if sel in te.index else 0,
                    "test_mean": te.loc[sel, "avg_net_return"] if sel in te.index else np.nan,
                    "test_ci_low": te.loc[sel, "ci_low"] if sel in te.index else np.nan,
                    "test_ci_high": te.loc[sel, "ci_high"] if sel in te.index else np.nan})
    return out


# ---------------------------------------------------------------------------------------------
def stage_variants(base: engine.Config) -> dict:
    return {
        "1_news_only_baseline": replace(base, name="news_only", news_cut=65, use_company_gate=False, use_event_gate=False,
                                        use_risk=False, use_buy_matrix=False),
        "2_news_plus_investment": replace(base, name="news_investment", use_company_gate=True, use_event_gate=True,
                                          use_risk=False, use_buy_matrix=False),
        "3_news_investment_risk": replace(base, name="news_investment_risk", use_risk=True, use_buy_matrix=False),
        "4_complete_five_stage": replace(base, name="complete", use_risk=True, use_buy_matrix=True),
    }


def summarise(name, c, res, feats):
    tr = res["trades"]
    row = {"strategy": name, "eligible_events": len(c), "rejected_pre_portfolio": int((c.reject_reason != "").sum()),
           "rejected_by_portfolio_rules": len(res["rejected"])}
    if len(tr):
        m = tr.merge(c[["event_id", "net_return", "source", "event_category", "event_subcategory", "company_band", "risk_static",
                        "regime", "target_pct", "stop_pct", "exit_reason", "hold_days", "mfe", "mae", "event_time_utc",
                        "gross_return", "slippage_cost", "entry_time", "exit_time"]].rename(columns={"net_return": "nr", "entry_time": "et2", "exit_time": "xt2"}),
                     on="event_id", how="left")
        eq = res["equity"]
        day = m.event_time_utc.dt.tz_convert(data.ET).dt.date
        b = cluster_boot(m.net_return.values, day.values)
        bench = np.array([spy_return(a, x) for a, x in zip(m.entry_time, m.exit_time)])
        alpha = m.net_return.values - bench
        ba = cluster_boot(alpha, day.values)
        row.update(perf(m.net_return.values, m.dollar_pnl.values))
        row.update({"ci_low": b["ci_low"], "ci_high": b["ci_high"], "p_mean_gt0": b["p_gt0"],
                    "market_adj_mean": float(np.nanmean(alpha)), "market_adj_ci_low": ba["ci_low"], "market_adj_ci_high": ba["ci_high"],
                    "total_portfolio_return": float(res["final_cash"] / engine.CAPITAL - 1),
                    "max_drawdown_realised": max_drawdown(eq), "sharpe_daily_if_enough_days": sharpe(eq),
                    "avg_hold_days": float(m.hold_days.mean()), "stop_freq": float(m.exit_reason.isin(["stop", "stop_gap", "trail"]).mean()),
                    "target_freq": float((m.exit_reason == "target").mean()), "time_exit_freq": float((m.exit_reason == "time").mean()),
                    "capital_utilisation_avg": float((tr.position_usd * (tr.exit_time - tr.entry_time).dt.total_seconds()).sum()
                                                     / (engine.CAPITAL * max(1.0, (tr.exit_time.max() - tr.entry_time.min()).total_seconds()))),
                    "kill_switch_triggered": res["halted"]})
    return row, (m if len(tr) else tr)


def random_baseline(feats, mat, cfg, n_trades: int, n_draws: int = 300) -> dict:
    """Random eligible entries (liquid, >$5, same exit rule, daily bars) -> distribution of mean net return."""
    ex = sim.ALL_EXITS[cfg.exit_name]
    dd = data.daily_by_symbol()
    syms = [s for s in data.universe().query("type=='stock'").symbol if s in dd]
    days = data.trading_days()
    days = days[(days >= "2021-06-01") & (days <= "2026-11-25")]
    res = []
    for k in range(n_draws):
        rr = []
        for _ in range(min(n_trades, 60)):
            s = syms[RNGI(len(syms))]; d = days[RNGI(len(days))]
            p = F.pf(s, d)
            if not (p.get("price", 0) >= 5 and p.get("adv_usd", 0) >= 10e6):
                continue
            t = pd.Timestamp(d, tz=data.ET).tz_convert("UTC") - pd.Timedelta(hours=2)   # pre-market of that day -> that day's open
            r = sim.simulate(s, t, "first", ex, p["atr_pct"], p["adv_usd"], allow_daily=True)
            if r is not None and r["source"] == "daily":
                rr.append(r["net_return"])
        if rr:
            res.append(np.mean(rr))
    res = np.array(res)
    return {"random_draws": len(res), "random_mean": float(res.mean()), "random_p5": float(np.percentile(res, 5)),
            "random_p95": float(np.percentile(res, 95))}


_rng = np.random.default_rng(777)


def RNGI(n):
    return int(_rng.integers(0, n))
