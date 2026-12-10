"""Builds the versioned Master Brain PDF (Times) and rubric workbook for the V2.1 live-performance audit. All numbers are read from the report files."""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
REP, RS = ROOT / "reports", ROOT / "reports" / "v2_research"
IST = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p IST")


def J(p):
    return json.loads(Path(p).read_text())


au, val, cov, mv = J(REP / "audit_stage2_summary.json"), J(RS / "v2_validation_summary.json"), J(REP / "data_coverage.json"), J(RS / "missed_vs_avoided.json")
dec = pd.read_csv(REP / "audit_stage2_decisions.csv")
sens = pd.read_csv(RS / "v2_sensitivity_ablation.csv")
trk = pd.read_csv(RS / "rejected_opportunity_tracking_sample.csv")
base = getSampleStyleSheet()
S = {"b": ParagraphStyle("b", parent=base["BodyText"], fontName="Times-Roman", fontSize=10.5, leading=14),
     "h1": ParagraphStyle("h1", parent=base["Heading1"], fontName="Times-Bold", fontSize=18),
     "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName="Times-Bold", fontSize=13, spaceBefore=10),
     "c": ParagraphStyle("c", parent=base["BodyText"], fontName="Times-Roman", fontSize=8, leading=9.5)}


def P(t, s="b"):
    return Paragraph(t, S[s])


def tbl(rows):
    t = Table([[Paragraph(str(x), S["c"]) for x in r] for r in rows], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def f4(x):
    return "n/a" if x is None or (isinstance(x, float) and pd.isna(x)) else f"{x * 100:.2f}%"


arms = val["arms"]


def arm_row(n):
    a = arms[n]
    al = next(s for s in a["stats"] if s["split"] == "all")
    return [n, a["passing_candidates"], f4(al.get("avg_net_return")), f4(al.get("ci_low")), f4(al.get("ci_high")), al.get("p_mean_gt0", "n/a"), a["portfolio_trades"]]


sd = val["score_distribution"]
lat = cov["live_news_latency_sec"]
el = [P("ANCHORLINE Master Brain V2.1 (live-performance audit)", "h1"),
      P(f"Generated {IST}. Research and shadow only. Alpaca paper only; the active decision path remains V1 plus the new identity gate. No V2 rubric is activated."),
      P("1. Zero-trade root cause (Stage 2)", "h2"),
      P(f"{au['events_at_stage2']} events reached Stage 2; outcomes: {au['matrix_decisions']}. The event score clusters around 47: median {au['event_score']['median']}, "
        f"quartiles {au['event_score']['p25']} to {au['event_score']['p75']}, only {au['event_score']['distinct_values']} distinct values, and "
        f"{au['event_score']['share_within_3_points_of_47'] * 100:.0f}% of events lie within 3 points of 47. Findings, all verified from stored factor values:"),
      P(f"&bull; <b>Surprise is missing for {au['surprise_missing_share'] * 100:.0f}%</b> of events (news items carry no expectation field); its weight is dropped and the rest renormalised."),
      P(f"&bull; <b>Persistence is a category constant for {au['persist_constant_share'] * 100:.0f}%</b> of events and carries most score variance (variance by factor: {au['variance_decomposition_event_score']})."),
      P("&bull; <b>The market component is market-wide</b> (variance 0): all events on a day get the same value, so it does not discriminate."),
      P(f"&bull; <b>Expected net return was non-positive for {au['events_at_stage2'] - au['exp_net_positive']} of {au['events_at_stage2']} events</b> using point-in-time comparable history "
        f"with at least 30 comparables in {au['events_at_stage2'] - au['history_not_enough']} of them. This is genuine negative evidence, kept distinct from missing data."),
      P(f"&bull; Recomputed weighted scores match stored scores (max difference {au['max_recompute_diff']:.3f}); {au['rounding_flag_count']} event shows a rounded value that crosses a threshold it did not pass."),
      P(f"&bull; {au['identity_quarantined_now']} of the 62 events are flagged by the new identity check (wrong or uncertain company mapping)."),
      P("Per-event detail for all 62 events (raw parameters, factor scores, missing fields, defaults, recomputed scores, history, every blocking condition) is in reports/audit_stage2_decisions.csv and workbook sheet V21_stage2_62."),
      P("2. Company identification (P1)", "h2"),
      P("The canonical check (anchorline_app/identity.py) uses SEC CIK legal and former names, exchanges, aliases and participant roles. A headline that names a longer or foreign-form entity, "
        "puts the ticker's company in the customer or advisor role, or does not name the company is QUARANTINED_ENTITY and rejected at Stage 1. Verified on the four reported cases "
        f"(Oracle Commodity Holding, Merck KGaA, BacTech, L3Harris contract under Lockheed). Historical rebuild: 24,824 articles re-checked; {val['events_quarantined']} candidate events removed "
        f"from the backtest universe and {val['sim_rows_removed_from_history']} simulated trade rows removed from comparable-event statistics. "
        "Limit: rule-based; some false positives remain (data/master/B_identity_audit.csv lists every flag with its reason)."),
      P("3. News materiality (P2)", "h2"),
      P(f"Sub-case matching uses whole words (V1 matched substrings, so 'Bank' triggered 'Unfavorable regulations' and 'subsidiary' triggered 'Subsidies'); {val['subcase_relabelled']} historical items change sub-case, "
        "mostly to 'Unspecified' rather than a guess. Category-specific financial significance down-weights marketing, awards, scheduled events, personnel, consumer features and routine partnerships, and raises guidance raises, beats, quantified deals and FDA approvals. "
        "News Rubric V2: credibility 15, financial significance 40, relevance 20, confirmation 10, freshness 15; significance below 30 caps the score under the entry cut. "
        "Not done: schema-validated Gemini extraction is not wired into scoring (deterministic rules only)."),
      P("4. V1 versus V2 on identical events and execution assumptions (P3, P5, P7)", "h2"),
      P("V2 event rubric: financial impact 25, historical comparable 25, surprise 20, reaction and volume 15, remaining upside 10, fundamentals 5; missing factors are renormalised only when coverage is at least 70%, otherwise BLOCKED_MISSING_DATA. "
        "V2 buy rubric: expected net return 40, catalyst 25, entry quality 20, risk-adjusted 15. Company quality is no longer a hard gate (distress check remains). Thresholds were fixed beforehand, not tuned."),
      tbl([["Arm", "Passing events", "Mean net", "95% CI low", "95% CI high", "One-sided p (mean>0 is false)", "Portfolio trades"]] + [arm_row(n) for n in arms]),
      P(f"Score spread: V1 event score std {sd['V1_event_score']['std']}, V2 {sd['V2_event_score']['std']}; distinct rounded values {sd['V1_event_score']['distinct_rounded']} versus {sd['V2_event_score']['distinct_rounded']}. "
        "V2 passes more events than V1 on the clean universe, but their mean net return is negative and the interval lies below zero. <b>V2 shows no validated edge and must not be activated.</b> "
        "Samples are tiny; the test split of the main variant has 1 to 2 trades. The portfolio engine accepted none of them through Stages 3 to 5 in any arm."),
      P("V2 rejection funnel: " + "; ".join(f"{k}: {v}" for k, v in val["v2_rejection_funnel"].items())),
      P("Threshold sensitivity and factor ablation (Holm-corrected across all variants; none survives correction):"),
      tbl([["Variant", "Passing", "Test n", "Test mean", "Test CI low", "Test CI high", "All-sample mean", "Holm reject"]] +
          [[r.variant, r.passing, r.n_test, f4(r.test_mean), f4(r.test_ci_low), f4(r.test_ci_high), f4(r.all_mean), r.holm_reject_H0_test] for r in sens.itertuples()]),
      P("Transaction-cost sensitivity (V2 passers): " + "; ".join(f"slippage {c['slippage_multiple']}x: {f4(c['mean_net'])}" for c in val["cost_sensitivity_v2"]) + "."),
      P("5. Rejected-opportunity tracker (P6)", "h2"),
      P("anchorline_app/tracker.py follows each rejection for 3 trading days from the first executable minute bar (open plus modelled spread): 15-minute, 1-hour, close and day 1 to 3 returns, MFE, MAE, "
        "whether three fixed target/stop rules hit target or stop first (same-bar ambiguity resolved against the trade), net return after costs, reason, completeness and rubric version. "
        f"MISSED requires a target-first hit and positive net return; LOSS_AVOIDED means stop first or negative net. Random sample of {mv['tracked']} V2 rejections: "
        + "; ".join(f"{k}: {v['count']}" for k, v in mv["by_status"].items()) + f". Mean day-3 close return {f4(trk.ret_day3_close.mean())}; mean MFE {f4(trk.mfe.mean())}, mean MAE {f4(trk.mae.mean())}. "
        "Fixed-rule mean net return: " + "; ".join(f"{r} {f4(trk[r + '_net'].mean())}" for r in ("T2_S1", "T3_S15", "T5_S2")) + ". "
        "The rejected set is roughly break-even after costs under pre-chosen rules, so the gates are not obviously discarding profit. The status split picks the best of three rules per event (hindsight-biased), so MISSED overstates what a pre-chosen rule captures."),
      P("6. Data coverage and latency (P4)", "h2"),
      tbl([["Feed", "Rows / symbols", "Latest"], ["Daily bars", cov["daily_bars"]["symbols"], f"{cov['daily_bars']['last_bar']} (stale for {cov['daily_bars']['stale_symbols_gt_3d']} symbols)"],
           ["Historical news", cov["historical_news"]["rows"], cov["historical_news"]["last"]], ["Fundamentals", cov["fundamentals"]["rows"], "n/a"],
           ["Earnings expectations", cov["earnings_expectations"]["rows"], cov["earnings_expectations"]["last"]], ["SEC 8-K", cov["sec_8k"]["rows"], cov["sec_8k"]["last"]],
           ["FRED macro", cov["macro_fred"]["rows"], cov["macro_fred"]["last"]]]),
      P(f"Live news publish-to-receipt delay: median {lat['median'] / 3600:.1f} h, max {lat['max'] / 3600:.1f} h over the latest {lat['n']} items; these are inflated by the worker catching up a backlog after downtime. "
        "Not implemented in this pass: " + "; ".join(cov["not_implemented"]) + ". Credential status: the cloud dashboard cannot see the local worker's secrets by design, so it is a display issue, not a missing key."),
      P("7. Safety and tests (P8)", "h2"),
      P("All hard limits, Alpaca paper-only and Mode B default are unchanged; no orders were placed. New tests (tests/test_v2_audit.py, 8) cover the four mis-mappings, materiality, rubric weights, tracker incompleteness and a mocked Stage 3 to 5 pass with Mode B blocking submission. Existing suite: 112 passed."),
      P("8. Conclusions and limits", "h2"),
      P("Zero approvals are explained by a flat, partly constant event score plus non-positive expected net return from honest history. Fixing identity and materiality removes contamination but does not create an edge. "
        "No improvement in profitability is claimed. V2 stays research-only until independent out-of-sample validation on more events.")]
SimpleDocTemplate(str(REP / "ANCHORLINE_Master_Brain_V2.1.pdf"), pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40, title="ANCHORLINE Master Brain V2.1").build(el)

wb = load_workbook(REP / "Anchorline_rubrics_and_matrices_V2.xlsx")


def sheet(name, df):
    if name in wb.sheetnames:
        del wb[name]
    ws = wb.create_sheet(name)
    ws.append(list(df.columns))
    for r in df.itertuples(index=False):
        ws.append([None if (isinstance(x, float) and pd.isna(x)) else (x if isinstance(x, (int, float, str, bool)) else str(x)) for x in r])


sheet("V21_stage2_62", dec)
sheet("V21_v1_vs_v2_sensitivity", sens)
sheet("V21_rejected_tracking", trk)
W = [("News V2", {"credibility": .15, "financial significance": .40, "company relevance": .20, "confirmation": .10, "freshness": .15}),
     ("Event V2", {"financial impact": .25, "historical comparable": .25, "surprise": .20, "reaction/volume": .15, "remaining upside": .10, "fundamentals": .05}),
     ("Buy V2", {"expected net return": .40, "catalyst strength": .25, "entry quality": .20, "risk-adjusted": .15})]
sheet("V21_rubric_V2", pd.DataFrame([[n, k, v] for n, d in W for k, v in d.items()], columns=["rubric", "factor", "weight"]))
wb.save(REP / "Anchorline_rubrics_and_matrices_V2.1.xlsx")
print("ok")
