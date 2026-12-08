"""Zero-trade root-cause funnel (V2 section 5). Reads existing outputs only; invents nothing.

Statuses (distinct, never conflated):
  REJECTED_NEGATIVE_EXPECTANCY   expected net return estimated and <= 0 with adequate evidence
  BLOCKED_MISSING_DATA           a required input is missing
  BLOCKED_INSUFFICIENT_EVIDENCE  fewer than the minimum prior comparable events (not evidence of losses)
  REJECTED_RISK                  mandatory safety / risk rule
  REJECTED_LOW_SCORE             score or matrix says reject/low
  WAITING_CONFIRMATION           matrix says wait
  QUALIFIED                      passed everything
"""
import json

import numpy as np
import pandas as pd

from .common import OUT

STATUSES = ["REJECTED_NEGATIVE_EXPECTANCY", "BLOCKED_MISSING_DATA", "BLOCKED_INSUFFICIENT_EVIDENCE", "REJECTED_RISK",
            "REJECTED_LOW_SCORE", "WAITING_CONFIRMATION", "QUALIFIED"]
MIN_N = 30


def status_for(r) -> str:
    """Map one scored candidate row (strategy 4 frame) to exactly one status, in pipeline order."""
    why = r.reject_reason or ""
    if why.startswith("required market data missing"):
        return "BLOCKED_MISSING_DATA"
    if why.startswith(("price below", "average daily dollar volume", "excessive price movement")):
        return "REJECTED_RISK"
    if why.startswith("news score"):
        return "REJECTED_LOW_SCORE"
    if why.startswith("investment matrix"):
        if "Wait" in why:
            return "WAITING_CONFIRMATION"
        if not np.isfinite(r.company_score):
            return "BLOCKED_MISSING_DATA"
        return "REJECTED_LOW_SCORE"
    if why.startswith("non-positive or unavailable"):
        if not np.isfinite(r.exp_net) or r.hist_n < MIN_N:
            return "BLOCKED_INSUFFICIENT_EVIDENCE"
        return "REJECTED_NEGATIVE_EXPECTANCY"
    return "QUALIFIED"


def build() -> dict:
    news = pd.read_parquet(OUT / "05_classified_news.parquet")
    cand = pd.read_parquet(OUT / "_all_candidates_scored.parquet")
    ev = pd.read_parquet(OUT / "_events.parquet")
    full = cand[cand.strategy == "4_complete_five_stage"].copy()
    full["status"] = [status_for(r) for r in full.itertuples()]

    # Stage ladder on the NEWS table (raw articles -> unique -> credible -> positive) then candidate table.
    n_raw = len(news)
    unique = news[~news.mandatory_rejection.str.contains("duplicate event")]
    credible = unique[~unique.mandatory_rejection.str.contains("unverified rumor|incorrect ticker|missing original|invalidated")]
    in_cat = credible[credible.event_category.isin(list("ABCD"))]
    positive = in_cat[in_cat.sentiment == "positive"]
    scored = positive[positive.news_score >= 50]
    stages = [
        ("Raw news", n_raw, n_raw, "-"),
        ("Unique events", len(unique), n_raw - len(unique), "duplicate event"),
        ("Credible events", len(credible), len(unique) - len(credible), "rumor / wrong ticker / invalidated"),
        ("Company-specific events (categories A-D)", len(in_cat), len(credible) - len(in_cat), "Other / macro category"),
        ("Positive events", len(positive), len(in_cat) - len(positive), "neutral / negative / mixed sentiment"),
        ("News-score qualified (>=50)", len(scored), len(positive) - len(scored), "news score < 50"),
    ]
    # candidate-table ladder (also includes 8-K earnings events and day/contradiction de-dup)
    pos = full[full.sentiment == "positive"]
    f = pos
    funnel = [{"stage": s, "incoming": None, "passing": int(p), "rejected": int(rj), "top_reason": reason} for s, p, rj, reason in
              [(a, b, c, d) for a, b, c, d in stages]]
    cnt = full.status.value_counts().to_dict()
    ladder2 = [
        ("Candidate events (positive sentiment, A-D, after same-day/contradiction de-dup)", len(full)),
        ("Positive-sentiment candidates", len(pos)),
        ("Pass mandatory data/liquidity/price/gap gates", int((full.reject_reason.str.startswith(("investment", "non-positive")) | (full.reject_reason == "")).sum())),
        ("Investment-matrix qualified", int(((full.reject_reason == "") | full.reject_reason.str.startswith("non-positive")).sum())),
        ("Expected return positive with adequate evidence (risk + buy checks follow in portfolio)", int((full.reject_reason == "").sum())),
    ]
    detail = {}
    for st in STATUSES:
        g = full[full.status == st]
        detail[st] = {"count": int(len(g)), "share": float(len(g) / len(full)),
                      "top_reasons": g.reject_reason.str.replace(r"\(.*\)", "", regex=True).value_counts().head(5).to_dict()}
    # root-cause evidence --------------------------------------------------------------
    ev_sub = full[full.exp_net.notna()]
    evidence = {
        "candidates_total": int(len(full)),
        "with_expected_return_estimate": int(len(ev_sub)),
        "expected_return_positive": int((ev_sub.exp_net > 0).sum()),
        "expected_return_mean": float(ev_sub.exp_net.mean()),
        "expected_return_max": float(ev_sub.exp_net.max()),
        "hist_n_median": float(full.hist_n.median()),
        "share_hist_n_below_30": float((full.hist_n < MIN_N).mean()),
        "company_band_counts": full.company_band.value_counts().to_dict(),
        "event_band_counts": full.event_band.value_counts().to_dict(),
        "stage2_matrix_counts": full.stage2_decision.value_counts().to_dict(),
        "event_score_std": float(full.event_score.std()),
        "profit_score_max": float(full.profit_score.max()),
        "buy_score_note": "profit_score maps expected net return to 0-100 with 0% -> 30; since expected returns are <= ~0, the 25% profitability term rarely exceeds 40, which caps buy scores below the 75 cutoff",
    }
    causes = [
        {"hypothesis": "Genuine absence of profitable opportunities", "verdict": "SUPPORTED, independent of gating",
         "evidence": f"Across ALL {evidence['with_expected_return_estimate']} candidates with an estimate (ignoring the investment matrix), mean expected net return is {evidence['expected_return_mean']*100:.3f}% and only {evidence['expected_return_positive']} ({evidence['expected_return_positive']/evidence['with_expected_return_estimate']*100:.1f}%) are positive (max {evidence['expected_return_max']*100:.2f}%). The raw entry/exit grid also had no confidence interval above zero."},
        {"hypothesis": "Insufficient data / evidence", "verdict": "PARTIAL",
         "evidence": f"{evidence['share_hist_n_below_30']*100:.1f}% of candidates had <30 prior comparable events (news history starts 2026-04-29; earnings only for 25 symbols)."},
        {"hypothesis": "Restrictive scoring thresholds", "verdict": "SUPPORTED: the LARGEST single eliminator",
         "evidence": f"The investment matrix removed {cnt.get('REJECTED_LOW_SCORE',0)+cnt.get('WAITING_CONFIRMATION',0)} of {len(full)} candidates ({(cnt.get('REJECTED_LOW_SCORE',0)+cnt.get('WAITING_CONFIRMATION',0))/len(full)*100:.0f}%) BEFORE expected return was tested. Company bands: {evidence['company_band_counts']}. Scores are sector percentiles averaged over 7 parts, so they centre near 50 and 'High >= 80' is rare by construction. Company score had only weak predictive value (Spearman 0.07), so this gate is unvalidated. Correction to the V1 narrative: the zero-trade result is NOT solely a negative-expectancy finding."},
        {"hypothesis": "Poor classifier differentiation", "verdict": "CONTRIBUTING",
         "evidence": "Audit: category 73.8%, sentiment 78.8%; news score saturates (38% >=80). Sentiment showed no gross return difference."},
        {"hypothesis": "Incorrect calculations / implementation defects", "verdict": "NOT FOUND (needs independent review)",
         "evidence": "Simulator, point-in-time joins and splits were exercised; no defect found, but the code has no independent unit tests yet (added in V2)."},
        {"hypothesis": "Missing analyst expectations", "verdict": "PARTIAL",
         "evidence": "EPS estimates exist for 25 of 98 stocks; revenue/guidance expectations unavailable -> 3 of 4 Category A parameters untestable."},
        {"hypothesis": "Overlapping / redundant scoring factors", "verdict": "LIKELY",
         "evidence": "Relevance, confirmation and freshness are ~100 for most official-sounding headlines; only significance varies."},
        {"hypothesis": "Multiple-testing correction", "verdict": "NOT THE CAUSE",
         "evidence": "Holm correction applied to selection reporting only; the engine's gates use expected-return > 0, not corrected tests."},
        {"hypothesis": "Execution assumptions", "verdict": "MINOR",
         "evidence": "Costs 2-8 bps/side. Gross sentiment returns were already ~0, so costs are not the cause."},
    ]
    out = {"stage_ladder_news": funnel, "stage_ladder_candidates": [{"stage": a, "count": b} for a, b in ladder2],
           "status_counts": {k: int(cnt.get(k, 0)) for k in STATUSES}, "status_detail": detail, "evidence": evidence, "root_causes": causes}
    json.dump(out, open(OUT / "zero_trade_funnel.json", "w"), indent=1, default=str)
    full[["event_id", "symbol", "source", "event_time_utc", "status", "reject_reason", "exp_net", "hist_n", "company_score", "event_score"]].to_csv(
        OUT / "zero_trade_event_status.csv", index=False)
    return out


if __name__ == "__main__":
    o = build()
    print(json.dumps({k: o[k] for k in ("stage_ladder_news", "stage_ladder_candidates", "status_counts")}, indent=1))
    print(json.dumps(o["evidence"], indent=1, default=str))
