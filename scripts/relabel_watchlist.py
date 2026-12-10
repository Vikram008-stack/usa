"""One-off: apply the relaxed watchlist floors to stage-2 rejections already stored (local SQLite and Supabase), using the scores saved in each journey.
Only rows with status REJECTED_LOW_SCORE / REJECTED_NEGATIVE_EXPECTANCY at stage2 can change, and only to WATCHLIST. Re-runnable.
Usage: python scripts/relabel_watchlist.py [--supabase]"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from anchorline_app import decision, store  # noqa: E402


def relabel(j):
    s2, s1 = j.get("stage2") or {}, j.get("stage1") or {}
    if j.get("status") not in ("REJECTED_LOW_SCORE", "REJECTED_NEGATIVE_EXPECTANCY") or j.get("final_stage") != "stage2" or "company_score" not in s2:
        return None
    if not decision.watch_ok(s1.get("news_score", 0), s2["company_score"], s2["event_score"], s2.get("distressed", False)):
        return None
    j["reason"] = f"shortlisted for research (company {s2['company_score']:.0f}, event {s2['event_score']:.0f}); NOT trade-ready: {j['reason']}"
    j["status"] = "WATCHLIST"
    return j


n = 0
for r in store.q("SELECT event_id, journey FROM news_events WHERE stage='stage2' AND status IN ('REJECTED_LOW_SCORE','REJECTED_NEGATIVE_EXPECTANCY')"):
    j = relabel(json.loads(r["journey"]))
    if j:
        store.ex("UPDATE news_events SET status='WATCHLIST', journey=? WHERE event_id=?", (json.dumps(j), r["event_id"]))
        n += 1
print("local relabelled:", n)
if "--supabase" in sys.argv:
    from anchorline_app import pg
    m = 0
    with pg.connect() as c:
        for eid, jr in c.execute("SELECT event_id, journey FROM news_events WHERE stage='stage2' AND status IN ('REJECTED_LOW_SCORE','REJECTED_NEGATIVE_EXPECTANCY')").fetchall():
            j = relabel(jr if isinstance(jr, dict) else json.loads(jr))
            if j:
                c.execute("UPDATE news_events SET status='WATCHLIST', journey=%s WHERE event_id=%s", (json.dumps(j), eid))
                m += 1
        c.commit()
    print("supabase relabelled:", m)
