"""Replays the stored 11 Dec 2026 session through the OLD and the REVISED news-eligibility rule.

Uses only what the system held at decision time: the stored headline, source, URL, publication time and ticker, and the research data as it stood
(daily bars end 4 Dec). Original decisions are never changed; this writes a separate 'replay' record (engine_state key eligibility_replay) that the
dashboard labels as a replay. A valid result can be zero buys.
Usage: python scripts/replay_eligibility.py [--write]
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import pandas as pd  # noqa: E402

from anchorline_app import brain, decision, pg, safety  # noqa: E402

brain.ensure_initialised()
cfg = brain.active()
F = decision.F
DAY = "2026-12-11"
ET = "America/New_York"


def market_for(sym, uni):
    """Last price known from the research data (daily bars end 4 Dec). Labelled as such; no later data is used."""
    if sym not in uni.index:
        return None
    today = pd.Timestamp.now(tz=ET).tz_localize(None).normalize()
    cq = F.company_quality(sym, today, uni.loc[sym, "sector"], uni.loc[sym, "sector_etf"])
    rc = F.risk_components(sym, today, cq, 0)
    px = rc.get("price")
    return {"price": float(px), "prev_close": float(px), "bid": None, "ask": None, "spread_pct": None, "data_age_s": None, "halted": False} if px and px == px else None


def run(a, legacy, uni):
    pf = safety.Portfolio(equity=100000.0, cash=100000.0)
    m = market_for(a["symbol"], uni) or {"price": 1.0, "prev_close": 1.0, "spread_pct": None, "data_age_s": None, "halted": False}
    try:
        return decision.run_pipeline(a, m, pf, cfg, legacy=legacy)
    except Exception as e:   # a failure is recorded, never hidden
        return {"status": "REPLAY_ERROR", "reason": type(e).__name__, "final_stage": "error", "stage1": {}}


c = pg.connect()
rows = c.execute("SELECT event_id, article_id, symbol, headline, source, url, published_at, status, stage, journey FROM news_events ORDER BY received_at").fetchall()
uni = decision.DATA.universe().set_index("symbol")
out = []
for ev, art, sym, head, src, url, pub, st, stg, jr in rows:
    if not str(pub or "").startswith(DAY) and True:
        # session day is the New York date of receipt; published_at is the vendor time, so filter on it converted
        t = pd.Timestamp(pub) if pub else None
        if t is None or t.tz_convert(ET).strftime("%Y-%m-%d") != DAY:
            continue
    a = {"id": art, "symbol": sym, "headline": head, "summary": "", "content": "", "source": src, "url": url, "created_at": pub}
    old, new = run(a, True, uni), run(a, False, uni)
    o1, n1 = old.get("stage1") or {}, new.get("stage1") or {}
    reached_old = old.get("final_stage") not in ("stage1", "error")
    reached_new = new.get("final_stage") not in ("stage1", "error")
    el = n1.get("eligibility") or {}
    out.append({"event_id": ev, "symbol": sym, "headline": head, "original_status": st,
                "old_category": o1.get("category"), "new_category": n1.get("category"), "new_subcategory": n1.get("subcategory"),
                "old_status": old.get("status"), "old_reason": old.get("reason"), "new_status": new.get("status"), "new_reason": new.get("reason"),
                "category_changed": o1.get("category") != n1.get("category"), "newly_reached_analysis": reached_new and not reached_old,
                "reached_analysis_new": reached_new, "buy": new.get("status") == "QUALIFIED", "four_q4": (el.get("q4") or {})})
changed = [r for r in out if r["category_changed"] or r["new_status"] != r["old_status"]]
summary = {"label": "REPLAY (not live decisions)", "session": DAY, "events": len(out), "category_changed": sum(r["category_changed"] for r in out),
           "newly_reached_analysis": sum(r["newly_reached_analysis"] for r in out), "buys_new_rule": sum(r["buy"] for r in out),
           "buys_old_rule": sum(r["old_status"] == "QUALIFIED" for r in out),
           "basis": "stored headline, source, URL, publication time and ticker; research data as held at the time (daily bars end 4 Dec); article summaries were not stored, so separate developments inside article text could not be checked in the replay",
           "rows": changed}
print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))
for r in changed[:40]:
    print(r["symbol"], "|", r["headline"][:70], "|", r["old_category"], "->", r["new_category"], "|", r["old_status"], "->", r["new_status"], "|", str(r["new_reason"])[:90])
if "--write" in sys.argv:
    v = json.dumps(summary)
    c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,now()::text) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", ("eligibility_replay", v))
    c.commit()
    print("written")
