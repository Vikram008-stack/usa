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


VARIANTS = {
    "v1_actual": dict(legacy=True, trial=None),
    "revised_logic": dict(legacy=False, trial=None),
    "revised+source_identity": dict(legacy=False, trial={"source": True}),
    "revised+freshness_schedule": dict(legacy=False, trial={"freshness": True}),
    "revised+configured_bands": dict(legacy=False, trial={"bands": True}),
    "revised+all_three_trials": dict(legacy=False, trial={"source": True, "freshness": True, "bands": True}),
}


def run(a, uni, **kw):
    pf = safety.Portfolio(equity=100000.0, cash=100000.0)
    m = market_for(a["symbol"], uni) or {"price": 1.0, "prev_close": 1.0, "spread_pct": None, "data_age_s": None, "halted": False}
    try:
        return decision.run_pipeline(a, m, pf, cfg, **kw)
    except Exception as e:   # a failure is recorded, never hidden
        return {"status": "REPLAY_ERROR", "reason": type(e).__name__, "final_stage": "error", "stage1": {}}


c = pg.connect()
rows = c.execute("SELECT event_id, article_id, symbol, headline, source, url, published_at, received_at, status, stage FROM news_events ORDER BY received_at").fetchall()
uni = decision.DATA.universe().set_index("symbol")
per = []
for ev, art, sym, head_, src, url, pub, rec, st, stg in rows:
    if pd.Timestamp(rec).tz_convert(ET).strftime("%Y-%m-%d") != DAY:
        continue
    a = {"id": art, "symbol": sym, "headline": head_, "summary": "", "content": "", "source": src, "url": url, "created_at": pub, "decision_time": rec}
    t_pub = pd.Timestamp(pub).tz_convert(ET)
    pre_open = (t_pub.hour, t_pub.minute) < (9, 30) or t_pub.hour >= 16 or t_pub.strftime("%Y-%m-%d") != DAY
    res = {k: run(a, uni, **v) for k, v in VARIANTS.items()}
    per.append({"event_id": ev, "symbol": sym, "headline": head_, "original_status": st, "pre_open_or_overnight": bool(pre_open), "res": res})


def reached(r):
    return r.get("final_stage") not in ("stage1", "error")


summary = {"label": "REPLAY (not live decisions)", "session": DAY, "events": len(per), "pre_open_or_overnight_events": sum(p["pre_open_or_overnight"] for p in per),
           "basis": "stored headline, URL (publisher), publication time and ticker; decision time = stored receipt time; research data as held then (daily bars end 4 Dec). Article summaries were not stored, so a separate development inside article text cannot be tested in replay.",
           "variants": {}}
for k in VARIANTS:
    rs = [p["res"][k] for p in per]
    summary["variants"][k] = {"reached_stage2": sum(reached(r) for r in rs), "stopped_stage1": sum(r.get("final_stage") == "stage1" for r in rs), "waiting_band": sum(r.get("status") == "WAITING_CONFIRMATION" and r.get("final_stage") == "stage1" for r in rs),
                              "watchlist": sum(r.get("status") == "WATCHLIST" for r in rs), "buys": sum(r.get("status") == "QUALIFIED" for r in rs),
                              "mean_news_score": round(sum((r.get("stage1") or {}).get("news_score", 0) for r in rs) / max(len(rs), 1), 1)}
v1, rv = "v1_actual", "revised_logic"
changes = {}
for k in VARIANTS:
    if k == v1:
        continue
    base = rv if k != rv else v1
    ch = [p for p in per if p["res"][k].get("status") != p["res"][base].get("status") or (p["res"][k].get("stage1") or {}).get("category") != (p["res"][base].get("stage1") or {}).get("category")]
    changes[k] = {"compared_with": base, "events_with_a_different_status_or_category": len(ch), "newly_reaching_stage2": sum(reached(p["res"][k]) and not reached(p["res"][base]) for p in per),
                  "stopped_that_v1_or_base_advanced": sum((not reached(p["res"][k])) and reached(p["res"][base]) for p in per)}
summary["changes"] = changes
# freshness: overnight/pre-open shown separately, plus the 19-hour example
fr = []
for p in per:
    r0, r1 = (p["res"]["revised_logic"].get("stage1") or {}), (p["res"]["revised+freshness_schedule"].get("stage1") or {})
    if r0.get("news_score") is not None and r1.get("news_score") is not None:
        fr.append({"pre_open": p["pre_open_or_overnight"], "age_h": r1.get("article_age_hours"), "delta": round(r1["news_score"] - r0["news_score"], 1)})
for flag, lab in ((True, "published pre-open or overnight"), (False, "published in regular hours")):
    sub = [x for x in fr if x["pre_open"] == flag]
    summary.setdefault("freshness_effect", {})[lab] = {"events": len(sub), "mean_score_change": round(sum(x["delta"] for x in sub) / max(len(sub), 1), 2), "worst_change": min((x["delta"] for x in sub), default=0)}
# source identity: publisher tiers
from collections import Counter
tiers = Counter(((p["res"]["revised+source_identity"].get("stage1") or {}).get("publisher") or {}).get("tier") for p in per)
summary["publisher_tiers"] = dict(tiers)
pubs = Counter(((p["res"]["revised+source_identity"].get("stage1") or {}).get("publisher") or {}).get("publisher") for p in per)
summary["top_publishers"] = pubs.most_common(8)
# examples
def row(p):
    r1, r2 = p["res"][v1], p["res"]["revised+all_three_trials"]
    return {"symbol": p["symbol"], "headline": p["headline"], "v1": [r1.get("status"), r1.get("reason")], "revised": [p["res"][rv].get("status"), p["res"][rv].get("reason")],
            "all_trials": [r2.get("status"), r2.get("reason")], "category_v1": (r1.get("stage1") or {}).get("category"), "category_revised": (p["res"][rv].get("stage1") or {}).get("category")}
cat_ex = [row(p) for p in per if "caterpillar" in p["headline"].lower() and "target" in p["headline"].lower()][:2]
watch_ex = [row(p) for p in per if p["res"][rv].get("status") == "WATCHLIST"][:3]
chg_ex = [row(p) for p in per if p["res"][v1].get("status") != p["res"][rv].get("status") or (p["res"][v1].get("stage1") or {}).get("category") != (p["res"][rv].get("stage1") or {}).get("category")][:6]
summary["examples"] = {"CAT": cat_ex, "watchlist": watch_ex, "changed": chg_ex}
print(json.dumps({k: v for k, v in summary.items() if k != "examples"}, indent=1))
print(json.dumps(summary["examples"], indent=1)[:3500])
Path(__file__).resolve().parent.parent.joinpath("docs", "rubric_replay_2026-12-11.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
if "--write" in sys.argv:
    c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,now()::text) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", ("eligibility_replay", json.dumps(summary)))
    c.commit()
    print("written")
