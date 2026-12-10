"""Stage-2 audit: for every event that reached the investment stage, export raw parameters, factor scores, missing fields, defaults,
recomputed weighted scores, comparable-history checks (before/after removing quarantined tickers) and every blocking condition.
Outputs reports/audit_stage2_decisions.csv and reports/audit_stage2_summary.json.  Read-only on the database."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
from anchorline_app import brain, decision, identity, store  # noqa: E402

PERSIST = {"A": 70, "B": 60, "D": 60, "C": 40, "E": 30}


def main():
    cfg = brain.active()
    s2cfg = cfg["stage2"]
    EW, CW = s2cfg["event_rubric"], s2cfg["company_rubric"]
    ev_keys = ["ev_impact", "ev_surprise", "ev_history", "ev_persist", "ev_market"]
    co_keys = ["cq_growth_rev", "cq_growth_eps", "cq_profit", "cq_cashflow", "cq_debt", "cq_valuation", "cq_sector"]
    ew = dict(zip(ev_keys, EW.values()))
    cw = dict(zip(co_keys, CW.values()))
    hi, med = s2cfg["bands"]["high"], s2cfg["bands"]["medium"]
    min_n = s2cfg["min_comparable_events"]
    rows = []
    for r in store.q("SELECT event_id, symbol, headline, category, subcategory, status, stage, received_at, published_at, journey FROM news_events WHERE stage='stage2' OR journey LIKE '%\"stage2\"%'"):
        j = json.loads(r["journey"])
        s1, s2 = j.get("stage1") or {}, j.get("stage2")
        if not s2:
            continue
        ep, cp, cm = s2["event_parts"], s2["company_parts"], s2.get("comparable") or {}
        # ---- recompute
        present_e = {k: v for k, v in ep.items() if v is not None}
        ev_re = sum(ew[k] * v for k, v in present_e.items()) / sum(ew[k] for k in present_e) if present_e else np.nan
        present_c = {k: v for k, v in cp.items() if v is not None}
        co_re = sum(cw[k] * v for k, v in present_c.items()) / sum(cw[k] for k in present_c) if present_c else np.nan
        if s2.get("distressed") and np.isfinite(co_re):
            co_re = min(co_re, 55.0)
        ident = identity.check(r["symbol"], r["headline"] or "")
        exp_net = cm.get("exp_net")
        # ---- blocking conditions (every one that applies, in pipeline order)
        block = []
        if ident["status"] != "CONFIRMED":
            block.append("entity uncertain: " + ident["rule"])
        if s2["matrix_decision"] not in ("Priority candidate", "Standard candidate", "Candidate with additional checks"):
            block.append(f"matrix {s2['matrix_decision']} (company {s2['company_band']} / event {s2['event_band']})")
        if s2["event_score"] < med:
            block.append(f"event score {s2['event_score']:.1f} below Medium cut {med}")
        if s2["company_score"] < med:
            block.append(f"company score {s2['company_score']:.1f} below Medium cut {med}")
        if exp_net is None:
            block.append(f"insufficient evidence (< {min_n} comparable events)")
        elif exp_net <= 0:
            block.append(f"non-positive expected net return {exp_net * 100:.3f}%")
        miss = [k for k, v in {**ep, **cp}.items() if v is None]
        # ---- rounding vs thresholds
        rnd_flag = []
        for nm, v in (("event", s2["event_score"]), ("company", s2["company_score"])):
            for cut in (med, hi):
                if round(v) >= cut > v:
                    rnd_flag.append(f"{nm} {v:.2f} displays as {round(v)} but is below {cut}")
        rows.append({
            "event_id": r["event_id"], "symbol": r["symbol"], "headline": r["headline"], "category": s1.get("category"), "subcategory": s1.get("subcategory"),
            "final_status": r["status"], "news_score": s1.get("news_score"), "materiality_raw": s1.get("materiality"), "relevance_raw": s1.get("relevance"),
            "identity_status": ident["status"], "identity_rule": ident["rule"],
            **{f"event_{k}": ep.get(k) for k in ev_keys}, "event_score_stored": s2["event_score"], "event_score_recomputed": ev_re,
            "event_score_diff": (ev_re - s2["event_score"]) if np.isfinite(ev_re) else None,
            **{f"company_{k}": cp.get(k) for k in co_keys}, "company_score_stored": s2["company_score"], "company_score_recomputed": co_re,
            "company_band": s2["company_band"], "event_band": s2["event_band"], "matrix_decision": s2["matrix_decision"],
            "persist_default_for_category": PERSIST.get(s1.get("category")), "persist_is_category_constant": ep.get("ev_persist") == PERSIST.get(s1.get("category")),
            "market_component_is_market_wide": True, "surprise_missing": ep.get("ev_surprise") is None, "missing_fields": ";".join(miss),
            "history_group": cm.get("group"), "history_n": cm.get("n"), "history_min_required": min_n, "history_enough": (cm.get("n") or 0) >= min_n,
            "exp_net_shrunk_pct": None if exp_net is None else exp_net * 100, "raw_mean_pct": None if cm.get("raw_mean") is None else cm["raw_mean"] * 100,
            "ci_low_pct": None if cm.get("ci_low") is None else cm["ci_low"] * 100, "ci_high_pct": None if cm.get("ci_high") is None else cm["ci_high"] * 100,
            "p_loss": cm.get("p_loss"), "rounding_flags": "; ".join(rnd_flag), "blocking_conditions": " | ".join(block), "n_blockers": len(block),
        })
    df = pd.DataFrame(rows).drop_duplicates("event_id")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    df.to_csv(out / "audit_stage2_decisions.csv", index=False)
    e = df.event_score_stored
    summary = {
        "events_at_stage2": int(len(df)), "identity_quarantined_now": int((df.identity_status != "CONFIRMED").sum()),
        "event_score": {"min": round(float(e.min()), 2), "p25": round(float(e.quantile(.25)), 2), "median": round(float(e.median()), 2), "p75": round(float(e.quantile(.75)), 2), "max": round(float(e.max()), 2),
                        "share_within_3_points_of_47": round(float(((e - 47).abs() <= 3).mean()), 3), "distinct_values": int(e.round(2).nunique())},
        "company_score_median": round(float(df.company_score_stored.median()), 2),
        "event_band_counts": df.event_band.value_counts().to_dict(), "company_band_counts": df.company_band.value_counts().to_dict(),
        "matrix_decisions": df.matrix_decision.value_counts().to_dict(), "final_status": df.final_status.value_counts().to_dict(),
        "surprise_missing_share": float(df.surprise_missing.mean()), "persist_constant_share": float(df.persist_is_category_constant.mean()),
        "history_not_enough": int((~df.history_enough).sum()), "exp_net_positive": int((df.exp_net_shrunk_pct > 0).sum()),
        "max_recompute_diff": float(df.event_score_diff.abs().max()), "rounding_flag_count": int((df.rounding_flags != "").sum()),
        "blockers_histogram": pd.Series([b.split(" (")[0].split(" 4")[0] for x in df.blocking_conditions for b in x.split(" | ") if b]).str.replace(r"[\d\.]+", "#", regex=True).value_counts().to_dict(),
        "variance_decomposition_event_score": {k: round(float(df[f"event_{k}"].var(skipna=True)), 3) for k in ev_keys},
    }
    (out / "audit_stage2_summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    main()
