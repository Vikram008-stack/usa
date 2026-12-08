"""Builds V2 deliverables from the live system state: Master Brain PDF (Times, IST), workbook additions, status report, schema doc.
Everything numeric is read from the repo's data files / brain config; nothing is typed in by hand except narrative text."""
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from anchorline.common import OUT, ROOT

from . import brain, execution, fin_matrix, store

REP = ROOT / "reports"
IST = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p IST")


def cfg():
    os.environ.setdefault("ANCHORLINE_DB", str(Path(tempfile.gettempdir()) / "anchorline_docs.db"))
    store.reset(Path(os.environ["ANCHORLINE_DB"]))
    brain.ensure_initialised()
    return brain.active()


def rows_of(v):
    if isinstance(v, dict):
        if v and all(not isinstance(x, (dict, list)) for x in v.values()):
            return [["Item", "Value"]] + [[str(k), str(x)] for k, x in v.items()]
        return [["Item", "Value"]] + [[str(k), json.dumps(x)[:160]] for k, x in v.items()]
    if isinstance(v, list) and v and isinstance(v[0], dict):
        cols = list(v[0])
        return [cols] + [[str(r.get(c, ""))[:60] for c in cols] for r in v]
    return [["Value"], [json.dumps(v)[:200]]]


def build_pdf(c):
    base = getSampleStyleSheet()
    S = {"b": ParagraphStyle("b", parent=base["BodyText"], fontName="Times-Roman", fontSize=10.5, leading=14),
         "h1": ParagraphStyle("h1", parent=base["Heading1"], fontName="Times-Bold", fontSize=18),
         "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName="Times-Bold", fontSize=13, spaceBefore=10),
         "c": ParagraphStyle("c", parent=base["BodyText"], fontName="Times-Roman", fontSize=8.5, leading=10)}
    P = lambda t, s="b": Paragraph(t, S[s])

    def tbl(data):
        t = Table([[Paragraph(str(x), S["c"]) for x in r] for r in data], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    f = json.loads((OUT / "zero_trade_funnel.json").read_text())
    m = fin_matrix.build()
    el = [P("ANCHORLINE Master Brain V2", "h1"), P(f"Generated {IST}. Active configuration version {c['_version']}. Paper and shadow operation only; real-money execution is permanently disabled."),
          P("1. Purpose and status", "h2"),
          P("ANCHORLINE converts US-equity news into a five-stage decision chain: news classification, investment analysis, risk analysis, buy and sizing, exit management. "
            "This document is the editable rule set (Master Brain) as currently active in the application, plus the evidence behind it. "
            "<b>No profitable configuration has been validated.</b> The historical engine produced zero qualifying trades, and this document does not present that as anything else."),
          P("2. Operating modes", "h2"), tbl([["Mode", "Name", "Broker orders"], ["A", "Historical research", "Never"], ["B", "Live shadow (default)", "Never; hypothetical fills only"],
                                           ["C", "Engineering paper test", "Paper only, after typed arming phrase, $2,500 cap, excluded from strategy metrics"],
                                           ["D", "Qualified autonomous paper", "Blocked until a validated, explicitly approved configuration exists"]]),
          P("3. Locked safety rules (cannot be changed automatically)", "h2"), tbl(rows_of(brain.SAFETY_LOCKED))]
    for key, title in [("stage1", "4. Stage 1: news classification"), ("stage2", "5. Stage 2: investment analysis"), ("stage3", "6. Stage 3: risk analysis"),
                       ("stage4", "7. Stage 4: buy decision and sizing"), ("stage5", "8. Stage 5: exit management")]:
        el += [PageBreak(), P(title, "h2")]
        for k, v in c[key].items():
            el += [P(f"<b>{k}</b>"), tbl(rows_of(v)), Spacer(1, 6)]
    el += [PageBreak(), P("9. Zero-trade root-cause analysis", "h2")]
    el += [tbl([["Status", "Count", "Share"]] + [[k, v["count"], f"{v['share']*100:.1f}%"] for k, v in f["status_detail"].items()])]
    for rc in f["root_causes"]:
        el += [Spacer(1, 4), P(f"<b>{rc['hypothesis']}</b>: {rc['verdict']}. {rc['evidence']}")]
    el += [PageBreak(), P("10. Financial-results matrix (4 x 4 x 4 x 4 = 256)", "h2"),
           P(f"Outcomes per parameter: positive, neutral, negative, unavailable. Only <b>{int((m.historical_n > 0).sum())}</b> combinations have real historical observations, "
             "because only the EPS surprise is observable in the free data. All other combinations show no statistics and the decision 'insufficient evidence'. Nothing is imputed. "
             "The full table is in the workbook sheet <i>A_fin_results_256</i>."),
           tbl([["EPS", "Revenue", "Margin", "Guidance", "n", "Avg return", "P(positive)", "Decision"]] +
               [[r.eps, r.revenue, r.margin, r.guidance, r.historical_n, "n/a" if pd.isna(r.avg_historical_return) else f"{r.avg_historical_return*100:.3f}%",
                 "n/a" if pd.isna(r.probability_positive) else f"{r.probability_positive*100:.1f}%", r.decision[:70]] for r in m[m.historical_n > 0].itertuples()]),
           P("11. Known limitations", "h2")]
    for t in ["Alpaca news history starts 2026-04-29 from a single publisher; timestamps are batch-quantised.", "Spreads are assumed (2-8 bps by liquidity tier); no historical quotes were downloaded.",
              "Alpha Vantage free tier covers 25 of 98 symbols for earnings estimates.", "Classifier is rule-based: audited accuracy 73.8% category, 78.8% sentiment; confidence scores are uncalibrated.",
              "Equity curve is realised-only. The company-quality score has weak predictive value (Spearman 0.07) and is unvalidated as a gate.",
              "The Figma design could not be accessed (HTTP 403, sign-in required); the interface uses a neutral design.", "The worker runs locally and stops if the host sleeps."]:
        el.append(P("&bull; " + t))
    REP.mkdir(exist_ok=True)
    SimpleDocTemplate(str(REP / "ANCHORLINE_Master_Brain_V2.pdf"), pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40, title="ANCHORLINE Master Brain V2").build(el)


def update_workbook(c):
    src = REP / "Anchorline_rubrics_and_matrices.xlsx"
    dst = REP / "Anchorline_rubrics_and_matrices_V2.xlsx"
    wb = load_workbook(src)
    for name in ("A_fin_results_256", "V2_zero_trade_funnel", "V2_event_status", "V2_safety_locked"):
        if name in wb.sheetnames:
            del wb[name]
    f = json.loads((OUT / "zero_trade_funnel.json").read_text())
    m = fin_matrix.build()
    ws = wb.create_sheet("A_fin_results_256")
    ws.append(list(m.columns))
    for r in m.itertuples(index=False):
        ws.append([None if (isinstance(x, float) and pd.isna(x)) else x for x in r])
    ws = wb.create_sheet("V2_zero_trade_funnel")
    ws.append(["status", "count", "share"])
    for k, v in f["status_detail"].items():
        ws.append([k, v["count"], round(v["share"], 4)])
    ws.append([]); ws.append(["hypothesis", "verdict", "evidence"])
    for rc in f["root_causes"]:
        ws.append([rc["hypothesis"], rc["verdict"], rc["evidence"]])
    ws = wb.create_sheet("V2_safety_locked")
    ws.append(["rule", "value (locked)"])
    for k, v in brain.SAFETY_LOCKED.items():
        ws.append([k, v])
    wb.save(dst)


def write_md():
    schema = store.SCHEMA.strip()
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "database_schema.sql").write_text(schema + "\n", encoding="utf-8")


if __name__ == "__main__":
    c = cfg()
    build_pdf(c)
    update_workbook(c)
    write_md()
    print("built", IST)
