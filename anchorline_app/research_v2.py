"""V1 vs V2 research harness (RESEARCH / SHADOW ONLY; nothing here activates a rubric or touches the live decision path).

Same historical events and the same execution assumptions (entry 'first', exit 'C', costs/slippage from the simulator, the same portfolio safety rules).
Arms:
  V1_original  contaminated comparable history (as originally published)
  V1_clean     identical V1 rubric after quarantined tickers are removed from events AND from comparable-event history
  V2           identity-clean + refined sub-cases + Rubric V2 (event, buy) + company quality demoted to a distress check
Thresholds are PRE-REGISTERED (the same numeric cut-offs V1 uses: 50 news, 60 event, 30 comparables, buy cuts 85/75/65) and are not tuned to raise trade
counts; the sensitivity table shows what other thresholds would do, with Holm correction across every variant tested.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from anchorline import data, decide, engine
from anchorline import validate as V
from anchorline.common import OUT
from anchorline.stats import assign_split, cluster_boot, holm, perf
from . import identity, materiality

EV_V2 = {"impact": .25, "history": .25, "surprise": .20, "reaction": .15, "upside": .10, "fundamentals": .05}
BUY_V2 = {"profit": .40, "catalyst": .25, "entry": .20, "riskadj": .15}
MIN_COVERAGE = 0.70
EVENT_CUT = 60.0
NEWS_CUT = 50.0
SPECIFIC_V1 = {"Future guidance", "Earnings surprise", "Revenue surprise", "Operating margin", "Mergers and acquisitions", "Joint ventures", "Strategic partnerships",
               "Contract cancellations", "Large contract wins", "Business expansion", "New customer acquisition", "Product recalls", "Cybersecurity incidents",
               "Product delays", "Product failures", "Patent approvals", "Product launches", "Technology breakthroughs", "Product upgrades", "FDA approvals", "Lawsuits",
               "Investigations", "Fines", "Regulatory approvals", "Subsidies", "Unfavorable regulations"}


def _rel_volume(df):
    """previous-day volume / mean of the 20 sessions before it (known before entry; a proxy, not an intraday confirmation)."""
    dd = data.daily_by_symbol()
    out = []
    for r in df[["symbol", "entry_time"]].itertuples(index=False):
        d = dd.get(r.symbol)
        if d is None or pd.isna(r.entry_time):
            out.append(np.nan)
            continue
        i = data.asof_idx(d["date"], r.entry_time.tz_convert(data.ET).tz_localize(None).normalize())
        out.append(d["v"][i] / np.nanmean(d["v"][max(0, i - 20):i]) if i >= 21 else np.nan)
    return np.array(out, float)


def relabel(feats, news):
    """V2 sub-case labels (whole-word patterns). A V1 specific label that V2 cannot confirm becomes 'Unspecified' (never guessed)."""
    f = feats.copy()
    isnews = f.source == "news"
    new = []
    for c, s, h, n in zip(f.event_category, f.event_subcategory, f.headline.fillna(""), isnews):
        if not n or c not in "ABCD":
            new.append(s)
            continue
        r = materiality.refine_subcase(c, h)
        new.append(r if r != materiality.UNSPECIFIED else (s if s not in SPECIFIC_V1 else materiality.UNSPECIFIED))
    f["subcase_v1"] = f.event_subcategory
    f["event_subcategory"] = new
    return f


def v2_scores(c: pd.DataFrame, news: pd.DataFrame) -> pd.DataFrame:
    c = c.copy()
    # ---- news score V2 (financial significance, identity-aware relevance)
    n = news.assign(event_id=lambda d: "NEWS-" + d.news_article_id.astype(str))[["event_id", "symbol", "score_credibility", "score_confirmation", "score_freshness", "score_relevance"]]
    c = c.merge(n, on=["event_id", "symbol"], how="left")
    sig, tier = [], []
    for r in c.itertuples():
        if r.source == "news":
            a = materiality.assess(r.event_category, r.event_subcategory, r.headline, None if pd.isna(r.deal_to_revenue_ratio) else r.deal_to_revenue_ratio)
            sig.append(a["financial_significance"]); tier.append(a["tier"])
        else:
            sig.append(r.ev_impact); tier.append("earnings")
    c["fin_sig_v2"], c["tier_v2"] = sig, tier
    cred = c.score_credibility.fillna(60)          # earnings 8-K rows have no article scores: use official-filing values
    conf = c.score_confirmation.fillna(100)
    rel = np.where(c.score_relevance.isna(), 100, c.score_relevance)
    c["news_score_v2"] = [materiality.news_score_v2(a, b, d, e) for a, b, d, e in zip(cred, c.fin_sig_v2, rel, conf)]
    # ---- event score V2
    rv = _rel_volume(c)
    gap = c.disp.values
    reaction_gap = np.clip(50 + gap * 100 * 25, 0, 100)
    reaction_vol = np.clip(50 + (rv - 1) * 50, 0, 100)
    c["ev2_impact"] = c.fin_sig_v2
    c["ev2_history"] = c.ev_history
    c["ev2_surprise"] = c.ev_surprise
    c["ev2_reaction"] = np.where(np.isfinite(reaction_gap) & np.isfinite(reaction_vol), (reaction_gap + reaction_vol) / 2,
                                 np.where(np.isfinite(reaction_gap), reaction_gap, np.nan))
    tgt = c.target_pct.replace(0, np.nan)
    c["ev2_upside"] = np.clip(100 * (1 - np.maximum(gap, 0) / tgt), 0, 100)
    c["ev2_fundamentals"] = c.company_score
    W = EV_V2
    parts = {k: c[f"ev2_{k}"] for k in W}
    num = sum(W[k] * parts[k].fillna(0) for k in W)
    den = sum(W[k] * parts[k].notna() for k in W)
    c["event_score_v2"] = num / den
    c["coverage_v2"] = den / sum(W.values())
    # ---- buy score V2 (no stage repeats the same information: company quality only enters via the distress check; news score is not re-weighted)
    c["buy_v2"] = (BUY_V2["profit"] * c.profit_score.fillna(0) + BUY_V2["catalyst"] * c.event_score_v2 + BUY_V2["entry"] * c.entry_quality
                   + BUY_V2["riskadj"] * (100 - c.risk_static))
    return c


def gates_v2(c, event_cut=EVENT_CUT, drop=None, identity_ok=None):
    """Sequential reason ('' = passes). drop: factor removed for ablation."""
    c = c.copy()
    if drop:
        W = {k: v for k, v in EV_V2.items() if k != drop}
        num = sum(W[k] * c[f"ev2_{k}"].fillna(0) for k in W)
        den = sum(W[k] * c[f"ev2_{k}"].notna() for k in W)
        c["event_score_v2"] = num / den
        c["coverage_v2"] = den / sum(W.values())
    why = []
    for r in c.itertuples():
        w = ""
        if not (np.isfinite(r.price) and np.isfinite(r.adv_usd) and np.isfinite(r.atr_pct)):
            w = "BLOCKED_MISSING_DATA: required market data missing"
        elif r.price < 5:
            w = "price below $5"
        elif r.adv_usd < 10e6:
            w = "ADV below $10M"
        elif r.news_score_v2 < NEWS_CUT:
            w = "news score V2 below 50"
        elif np.isfinite(r.disp) and r.disp > .03:
            w = "gap > 3% before entry"
        elif r.distressed is True:
            w = "company distress"
        elif r.coverage_v2 < MIN_COVERAGE:
            w = "BLOCKED_MISSING_DATA: event-score coverage below 70%"
        elif r.event_score_v2 < event_cut:
            w = f"event score V2 below {event_cut:.0f}"
        elif not np.isfinite(r.exp_net) or (r.hist_n or 0) < 30:
            w = "BLOCKED_INSUFFICIENT_EVIDENCE: fewer than 30 comparable events"
        elif r.exp_net <= 0:
            w = "REJECTED_NEGATIVE_EXPECTANCY"
        why.append(w)
    c["reject_v2"] = why
    return c


def rescore_v2(cfg):
    def f(r, port_risk):
        risk = r.risk_static + engine.F.W_RISK["portfolio"] * port_risk
        rclass = engine.risk_class(risk, cfg.risk_cuts)
        buy = (BUY_V2["profit"] * (r.profit_score if np.isfinite(r.profit_score) else 0) + BUY_V2["catalyst"] * r.event_score_v2
               + BUY_V2["entry"] * r.entry_quality + BUY_V2["riskadj"] * (100 - risk))
        return risk, rclass, buy, engine.buy_action(buy, rclass, cfg.buy_cuts)
    return f


def split_stats(tr, value="net_return"):
    out = []
    if not len(tr):
        return out
    tr = tr.copy()
    tr["split"] = assign_split(tr[["source", "event_time_utc", "exit_time"]])
    for sp, g in list(tr.groupby("split")) + [("all", tr)]:
        b = cluster_boot(g[value].values, g.event_time_utc.dt.tz_convert(data.ET).dt.date.values)
        out.append({"split": sp, **perf(g[value].values), "ci_low": b["ci_low"], "ci_high": b["ci_high"], "p_mean_gt0": b["p_gt0"]})
    return out


def run(outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    feats, mat = V.load()
    news = pd.read_parquet(OUT / "05_classified_news.parquet")
    cfg = engine.Config(entry_mode="first", exit_name="C")
    bad = identity.quarantined_events()
    log = {"events_total": int(len(feats))}
    # ----- V1 original: as published
    v1o = decide.build_candidates(feats, mat, cfg)
    # ----- identity-clean universe
    keep = [(e, s) not in bad for e, s in zip(feats.event_id, feats.symbol)]
    feats_c = feats[keep].reset_index(drop=True)
    mat_c = mat[[(e, s) not in bad for e, s in zip(mat.event_id, mat.symbol)]]
    log["events_quarantined"] = int(len(feats) - len(feats_c))
    log["sim_rows_removed_from_history"] = int(len(mat) - len(mat_c))
    v1c = decide.build_candidates(feats_c, mat_c, cfg)
    # ----- V2 candidates: refined sub-cases rebuild the comparable groups
    feats_v2 = relabel(feats_c, news)
    log["subcase_relabelled"] = int((feats_v2.event_subcategory != feats_v2.subcase_v1).sum())
    v2c = decide.build_candidates(feats_v2, mat_c, cfg)
    v2c = v2_scores(v2c, news)
    v2c = gates_v2(v2c)
    # ----- score distribution / root cause comparison
    def dist(s):
        s = s.dropna()
        mode = s.round(0).mode().iloc[0]
        return {"n": int(len(s)), "std": round(float(s.std()), 2), "p5": round(float(s.quantile(.05)), 1), "median": round(float(s.median()), 1), "p95": round(float(s.quantile(.95)), 1),
                "distinct_rounded": int(s.round(0).nunique()), "share_within_3_of_mode": round(float(((s - mode).abs() <= 3).mean()), 3), "mode": float(mode)}
    log["score_distribution"] = {"V1_event_score": dist(v1c.event_score), "V2_event_score": dist(v2c.event_score_v2),
                                 "V1_news_score": dist(v1c.news_score), "V2_news_score": dist(v2c.news_score_v2)}
    # ----- arm results (candidate level + portfolio level)
    def trades_of(df, mask):
        t = df[mask].copy()
        t["event_time_utc"] = pd.to_datetime(t.event_time_utc, utc=True)
        return t
    v1_pass = lambda d: (d.reject_reason == "")
    arms = {"V1_original": (v1o, v1_pass(v1o)), "V1_clean": (v1c, v1_pass(v1c)), "V2": (v2c, v2c.reject_v2 == "")}
    res = {}
    for name, (df, m) in arms.items():
        tr = trades_of(df, m)
        res[name] = {"passing_candidates": int(len(tr)), "stats": split_stats(tr)}
        ok = df[m].copy()
        if name == "V2":
            ok["event_score"] = ok.event_score_v2
            pr = engine.run_portfolio(ok, cfg, rescore_v2(cfg)) if len(ok) else {"trades": pd.DataFrame(), "rejected": pd.DataFrame()}
        else:
            pr = engine.run_portfolio(ok, cfg, lambda r, p, c=cfg: decide.final_rescore(r, p, c)) if len(ok) else {"trades": pd.DataFrame(), "rejected": pd.DataFrame()}
        ptr = pr["trades"]
        res[name]["portfolio_trades"] = int(len(ptr))
        res[name]["portfolio_avg_net_return"] = float(ptr.net_return.mean()) if len(ptr) else None
        res[name]["portfolio_total_dollar_pnl"] = float(ptr.dollar_pnl.sum()) if len(ptr) else 0.0
        if len(ptr):
            ptr.to_csv(outdir / f"portfolio_trades_{name}.csv", index=False)
    log["arms"] = res
    # ----- V2 rejection funnel
    fun = v2c.reject_v2.replace("", "PASSED").str.replace(r"\d+", "#", regex=True).value_counts()
    log["v2_rejection_funnel"] = fun.to_dict()
    v1f = v1c.reject_reason.replace("", "PASSED").str.replace(r"\(.*\)", "", regex=True).value_counts()
    log["v1_clean_rejection_funnel"] = v1f.to_dict()
    # ----- threshold sensitivity + ablation + cost sensitivity (candidate level; multiple-testing corrected)
    variants = []
    for cut in (50, 55, 60, 65, 70):
        g = gates_v2(v2c, event_cut=cut)
        variants.append(("event_cut_%d" % cut, g[g.reject_v2 == ""]))
    for k in EV_V2:
        g = gates_v2(v2c, drop=k)
        variants.append(("ablate_" + k, g[g.reject_v2 == ""]))
    rows = []
    for name, tr in variants:
        tr = trades_of(tr, np.ones(len(tr), bool))
        st = {s["split"]: s for s in split_stats(tr)}
        t = st.get("test", {})
        rows.append({"variant": name, "passing": int(len(tr)), "n_test": t.get("trades", 0), "test_mean": t.get("avg_net_return"), "test_ci_low": t.get("ci_low"),
                     "test_ci_high": t.get("ci_high"), "test_p": t.get("p_mean_gt0"), "all_mean": st.get("all", {}).get("avg_net_return"), "all_n": st.get("all", {}).get("trades", 0),
                     "all_p": st.get("all", {}).get("p_mean_gt0")})
    sens = pd.DataFrame(rows)
    pv = [x if x is not None and np.isfinite(x) else 1.0 for x in sens.test_p]
    sens["holm_reject_H0_test"] = holm(pv)
    sens["bonferroni_p"] = [min(1.0, p * len(pv)) for p in pv]
    sens.to_csv(outdir / "v2_sensitivity_ablation.csv", index=False)
    cost = []
    base = v2c[v2c.reject_v2 == ""]
    for k in (0.0, 1.0, 2.0, 3.0):
        x = base.net_return - (k - 1.0) * base.slippage_cost
        cost.append({"slippage_multiple": k, "n": int(len(x)), "mean_net": float(x.mean()) if len(x) else None})
    log["cost_sensitivity_v2"] = cost
    # ----- event-category performance (all clean candidates vs V2 passers)
    allc = v1c.groupby(["source", "event_category"]).net_return.agg(["count", "mean"]).reset_index().rename(columns={"count": "n_all", "mean": "mean_net_all"})
    pas = v2c[v2c.reject_v2 == ""].groupby(["source", "event_category"]).net_return.agg(["count", "mean"]).reset_index().rename(columns={"count": "n_v2_pass", "mean": "mean_net_v2_pass"})
    allc.merge(pas, how="left", on=["source", "event_category"]).to_csv(outdir / "category_performance.csv", index=False)
    # ----- chronological walk-forward by quarter (rules fixed; history is point-in-time)
    q = v2c.copy()
    q["quarter"] = pd.to_datetime(q.event_time_utc, utc=True).dt.tz_convert(None).dt.to_period("Q").astype(str)
    wf = q.groupby("quarter").apply(lambda g: pd.Series({"candidates": len(g), "v2_pass": int((g.reject_v2 == "").sum()),
                                                          "v2_pass_mean_net": float(g.loc[g.reject_v2 == "", "net_return"].mean()) if (g.reject_v2 == "").any() else np.nan,
                                                          "all_candidates_mean_net": float(g.net_return.mean())}), include_groups=False).reset_index()
    wf.to_csv(outdir / "walk_forward_by_quarter.csv", index=False)
    # ----- export candidate-level V2 table for the dashboard / audit
    keepc = ["event_id", "symbol", "source", "event_category", "event_subcategory", "subcase_v1", "event_time_utc", "headline", "news_score", "news_score_v2", "fin_sig_v2", "tier_v2",
             "event_score", "event_score_v2", "coverage_v2", "ev2_impact", "ev2_history", "ev2_surprise", "ev2_reaction", "ev2_upside", "ev2_fundamentals", "hist_n", "exp_net",
             "buy_v2", "reject_v2", "net_return"]
    v2c[keepc].to_csv(outdir / "v2_candidates.csv", index=False)
    v1c.assign(passes=v1_pass(v1c))[["event_id", "symbol", "event_score", "company_score", "stage2_decision", "exp_net", "reject_reason", "net_return"]].to_csv(outdir / "v1_clean_candidates.csv", index=False)
    (outdir / "v2_validation_summary.json").write_text(json.dumps(log, indent=1, default=str), encoding="utf-8")
    return log, sens, wf
