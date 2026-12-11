"""Stage 2 blocker analysis and single-parameter sensitivity, on stored decisions (version-1 decisions are read, never modified).

For every event that reached Stage 2: the FIRST rule that stopped it (in the order the deployed code applies them) and EVERY rule that would still block it.
Then: if ONE cut-off alone is changed, how many events would actually reach Stage 3 (Risk)? Session (11 Dec ET) and all-time counts are kept separate.
Nothing here changes a threshold: every alternative cut-off is UNVALIDATED (no held-out evidence after costs).
Usage: python scripts/rubric_sensitivity.py [--write]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import pandas as pd  # noqa: E402

from anchorline import engine  # noqa: E402
from anchorline_app import pg  # noqa: E402

MIN_N = 30
BASE = {"company_cuts": (80.0, 60.0), "event_cuts": (80.0, 60.0), "min_exp_net": 0.0}


def gates(s2, p):
    """Independent verdict of each Stage 2 rule for one event under parameters p."""
    cs = s2.get("comparable") or {}
    exp, n = cs.get("exp_net"), cs.get("n")
    cb = engine.band(s2.get("company_score") if s2.get("company_score") is not None else 0, p["company_cuts"])
    eb = engine.band(s2.get("event_score") if s2.get("event_score") is not None else 0, p["event_cuts"])
    m = engine.stage2_matrix(cb, eb)
    return {"evidence": exp is not None, "company_band": cb != "Low", "event_band": eb != "Low",
            "matrix": m in ("Priority candidate", "Standard candidate", "Candidate with additional checks"),
            "net_return": exp is not None and exp > p["min_exp_net"], "_matrix": m, "_cb": cb, "_eb": eb}


def first_stop(g):
    if not g["evidence"]:
        return "not enough similar past events"
    if not g["matrix"]:
        return f"investment matrix ({g['_cb']} company / {g['_eb']} event = {g['_matrix']})"
    if not g["net_return"]:
        return "similar past events do not make money after costs"
    return None


def reaches_risk(g):
    return g["evidence"] and g["matrix"] and g["net_return"]


c = pg.connect()
rows = c.execute("SELECT event_id, symbol, headline, status, received_at, journey FROM news_events WHERE stage IN ('stage2','stage3','stage4') ORDER BY received_at").fetchall()
ev = []
for eid, sym, head, st, rec, jr in rows:
    j = json.loads(jr) if isinstance(jr, str) else jr
    s2 = (j or {}).get("stage2")
    if not s2:
        continue
    day = pd.Timestamp(rec).tz_convert("America/New_York").strftime("%Y-%m-%d")
    ev.append((eid, sym, head, st, day, s2))


def analyse(subset, label):
    out = {"label": label, "events": len(subset), "reach_risk_v1": sum(1 for *_, s2 in subset if reaches_risk(gates(s2, BASE)))}
    detail = []
    for eid, sym, head, st, day, s2 in subset:
        g = gates(s2, BASE)
        blocks = [k for k, t in (("not enough similar past events", g["evidence"]), ("company score below the Medium cut-off", g["company_band"]),
                                 ("event score below the Medium cut-off", g["event_band"]), ("matrix does not allow it", g["matrix"]), ("past events lose money after costs", g["net_return"])) if not t]
        detail.append({"event_id": eid, "symbol": sym, "headline": head[:90], "v1_status": st, "first_stop": first_stop(g), "all_blocks": blocks,
                       "company_score": s2.get("company_score"), "event_score": s2.get("event_score"), "exp_net_pct": None if (s2.get("comparable") or {}).get("exp_net") is None else round(s2["comparable"]["exp_net"] * 100, 3),
                       "n": (s2.get("comparable") or {}).get("n"), "fallback": (s2.get("comparable") or {}).get("group")})
    sens = {}
    for name, alts in (("company_cuts", [(80, 60), (70, 60), (65, 50), (60, 50), (50, 40)]), ("event_cuts", [(80, 60), (70, 60), (65, 50), (60, 50), (50, 40)]), ("min_exp_net", [0.0, -0.001, -0.002, -1.0])):
        sens[name] = []
        for a in alts:
            p = {**BASE, name: a}
            sens[name].append({"value": a if name != "min_exp_net" else (None if a <= -1 else f"{a * 100:+.1f}%"), "reach_risk": sum(1 for *_, s2 in subset if reaches_risk(gates(s2, p)))})
    p_all = {"company_cuts": (50, 40), "event_cuts": (50, 40), "min_exp_net": -1.0}
    sens["all_three_relaxed_together"] = sum(1 for *_, s2 in subset if reaches_risk(gates(s2, p_all)))
    cs = [s2.get("company_score") for *_, s2 in subset if s2.get("company_score") is not None]
    es = [s2.get("event_score") for *_, s2 in subset if s2.get("event_score") is not None]
    dist = lambda v: {"max": round(max(v), 1), "median": round(sorted(v)[len(v) // 2], 1), "min": round(min(v), 1)} if v else None
    return {**out, "AD_comparison": compare_ad(subset), "company_score_distribution": dist(cs), "event_score_distribution": dist(es), "sensitivity": sens, "detail": detail}


def compare_ad(subset):
    runs = {"A baseline (company Medium floor 60, event 60)": (60, 60), "B company floor 55 only": (55, 60), "C event floor 55 only": (60, 55), "D both 55": (55, 55)}
    base = {e[0]: gates(e[5], {**BASE, "company_cuts": (80.0, 60), "event_cuts": (80.0, 60)}) for e in subset}
    out = {}
    for name, (cf, ef) in runs.items():
        p = {**BASE, "company_cuts": (80.0, float(cf)), "event_cuts": (80.0, float(ef))}
        g = {e[0]: gates(e[5], p) for e in subset}
        out[name] = {"changed_company_band": sum(g[k]["_cb"] != base[k]["_cb"] for k in g), "changed_event_band": sum(g[k]["_eb"] != base[k]["_eb"] for k in g),
                     "changed_matrix_decision": sum(g[k]["_matrix"] != base[k]["_matrix"] for k in g),
                     "clear_matrix": sum(g[k]["matrix"] for k in g), "clear_every_stage2_gate": sum(reaches_risk(g[k]) for k in g),
                     "blocked_only_by_net_return": sum(1 for k in g if g[k]["evidence"] and g[k]["matrix"] and not g[k]["net_return"]),
                     "blocked_by_missing_evidence": sum(1 for k in g if not g[k]["evidence"])}
    return out


sess = [e for e in ev if e[4] == "2026-12-11"]
res = {"label": "Stage 2 blockers and single-parameter sensitivity (UNVALIDATED alternatives; version-1 decisions preserved)", "session_2026_12_11": analyse(sess, "11 Dec session (ET)"), "all_time": analyse(ev, "all-time since 8 Dec")}
for k in ("session_2026_12_11", "all_time"):
    r = res[k]
    print(f"\n== {r['label']}: {r['events']} events reached Stage 2; {r['reach_risk_v1']} reach Risk under version 1")
    for k2, v2 in r["AD_comparison"].items():
        print("  ", k2, v2)
    print("  company score", r["company_score_distribution"], "| event score", r["event_score_distribution"])
    for n_, v in r["sensitivity"].items():
        print(" ", n_, v)
if "--write" in sys.argv:
    c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,now()::text) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", ("stage2_sensitivity", json.dumps(res)))
    c.commit()
    print("written")
Path(__file__).resolve().parent.parent.joinpath("docs", "stage2_sensitivity.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
