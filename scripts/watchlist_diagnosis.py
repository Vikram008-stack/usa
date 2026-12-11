"""Diagnoses the 12 watchlisted events of 11 Dec ET, replays the ONE candidate promotion rule (company >= 50, event >= 60) against v1, backfills the
explicit watch entries (state, next check, expiry) and writes the result to engine_state 'watchlist_diagnosis'. Original decisions are never modified.
Usage: python scripts/watchlist_diagnosis.py [--write]"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from anchorline_app import brain, decision, pg, safety, watch  # noqa: E402
from anchorline import engine as E  # noqa: E402
from anchorline import decide as D  # noqa: E402
from scripts.replay_eligibility import market_for  # noqa: E402

brain.ensure_initialised()
cfg = brain.active()
uni = decision.DATA.universe().set_index("symbol")
c = pg.connect()
rows = c.execute("SELECT event_id,article_id,symbol,headline,source,url,published_at,received_at,status,stage,journey FROM news_events ORDER BY received_at").fetchall()
ET = "America/New_York"
sess = [r for r in rows if pd.Timestamp(r[7]).tz_convert(ET).strftime("%Y-%m-%d") == "2026-12-11"]
j_of = lambda r: json.loads(r[10]) if isinstance(r[10], str) else r[10]
reach2 = [r for r in sess if r[9] == "stage2"]
watchl = [r for r in reach2 if r[8] == "WATCHLIST"]
funnel = {"events": len(sess), "passed_news": len(reach2), "watchlisted": len(watchl), "skipped_at_investment": len(reach2) - len(watchl), "reached_risk": sum(1 for r in sess if r[9] in ("stage3", "stage4"))}
table, wl_entries, replay = [], {}, []
pf = safety.Portfolio(equity=100000.0, cash=100000.0)
for r in watchl:
    j = j_of(r)
    s2 = j["stage2"]
    cs = s2["comparable"]
    bl = watch.blockers(j)
    failed = [f"{b['rule']}: {b['actual']} (required: {b['required']})" for b in bl]
    ent = watch.make_entry(j, {"id": r[1], "symbol": r[2], "headline": r[3], "summary": "", "source": r[4], "url": r[5], "created_at": r[6]}, r[7])
    wl_entries[r[0]] = ent
    table.append({"event_id": r[0], "ticker": r[2], "event": r[3], "company_score": round(s2["company_score"], 1), "company_band": s2["company_band"], "event_score": round(s2["event_score"], 1), "event_band": s2["event_band"],
                  "expected_net_return_pct": None if cs.get("exp_net") is None else round(cs["exp_net"] * 100, 3), "sample": cs.get("n"), "group": cs.get("group"),
                  "fallback_level": cs.get("fallback_level"), "failed_rules": failed, "what_would_change": [b["change"] for b in bl], "last_recheck": "never: the worker only processes newly arrived articles"})
    # v1 vs trial rule, replayed with decision-time information (stored headline/URL/time; research data as of 4 Dec)
    a = {"id": r[1], "symbol": r[2], "headline": r[3], "summary": "", "content": "", "source": r[4], "url": r[5], "created_at": r[6], "decision_time": r[7]}
    m = market_for(r[2], uni) or {"price": 1.0, "prev_close": 1.0, "spread_pct": None, "data_age_s": None, "halted": False}
    v1 = decision.run_pipeline(a, m, pf, cfg)
    tr = decision.run_pipeline(a, m, pf, cfg, promotion=watch.PROMOTION, score_cap={"event_score": s2["event_score"]})
    promoted = bool((tr.get("stage2") or {}).get("promotion"))
    # counterfactual (NOT a decision): had expected return been a hypothetical +0.05%, would the promoted item pass Risk and Buy?
    cf = None
    if promoted:
        orig = decision.comparable_stats
        decision.comparable_stats = lambda *a_, **k_: {**orig(*a_, **k_), "exp_net": 0.0005}
        try:
            x = decision.run_pipeline(a, m, pf, cfg, promotion=watch.PROMOTION, score_cap={"event_score": s2["event_score"]})
        finally:
            decision.comparable_stats = orig
        cf = {"status": x["status"], "reason": x["reason"], "risk_class": (x.get("stage3") or {}).get("class"), "buy_score": (x.get("stage4") or {}).get("buy_score"), "buy_parts": (x.get("stage4") or {}).get("buy_parts")}
    replay.append({"event_id": r[0], "ticker": r[2], "v1": [v1["status"], v1["final_stage"]], "trial": [tr["status"], tr["final_stage"], tr["reason"]], "promoted": promoted,
                   "reached_risk": bool(tr.get("stage3")), "reached_buy": tr["status"] == "QUALIFIED", "counterfactual_if_return_were_+0.05pct": cf})
pro = [x for x in replay if x["promoted"]]
conv = {"v1": {"events": funnel["events"], "passed_news": funnel["passed_news"], "watchlisted": funnel["watchlisted"], "reached_risk": 0, "bought": 0},
        "trial_rule_on_the_12": {"watchlisted": 12, "promoted_to_risk_candidate": len(pro), "reached_risk": sum(x["reached_risk"] for x in replay), "reached_buy": sum(x["reached_buy"] for x in replay),
                                 "skipped_no_positive_return": sum(1 for r in watchl if (j_of(r)["stage2"]["comparable"].get("exp_net") or 0) <= 0)}}
# can ANY historical group reach the buy matrix? best expected net return among groups with >= 30 events vs the return the buy score needs
h = decision._history(cfg["stage5"]["entry_mode"] if "entry_mode" in cfg["stage5"] else "first", cfg["stage5"]["selected_strategy"])
g = h.groupby(["source", "event_category", "event_subcategory"]).agg(n=("net_return", "size"), mean=("net_return", "mean")) if "net_return" in h.columns else None
best = None
if g is not None:
    g = g[g.n >= 30]
    best = {"groups_with_30plus": int(len(g)), "best_mean_net_return_pct": round(float(g["mean"].max()) * 100, 3), "groups_with_positive_mean": int((g["mean"] > 0).sum())}
need = {"buy_cut_standard": 75, "profit_score_for_exp_net_+0.1pct": round(E.map_profit(0.001), 1), "profit_score_for_exp_net_+1.0pct": round(E.map_profit(0.01), 1), "profit_score_for_exp_net_+2.0pct": round(E.map_profit(0.02), 1)}
# buy score a perfect-looking candidate gets: news 90, company 90, event 85 (High), risk 20, entry 50, at various expected returns
def buy(news, comp, ev, prof, risk, entry): return round(.2 * news + .25 * ((comp + ev) / 2) + .25 * prof + .2 * (100 - risk) + .1 * entry, 1)
feas = {"promoted_type (news 70, company 56, event 61, risk 25, entry 50)": {f"exp_net {x}%": buy(70, 56, 61, E.map_profit(x / 100), 25, 50) for x in (0.1, 0.5, 1.0, 2.0)},
        "strong (news 90, company 90, event 85, risk 20, entry 50)": {f"exp_net {x}%": buy(90, 90, 85, E.map_profit(x / 100), 20, 50) for x in (0.1, 0.5, 1.0, 2.0)}}
out = {"label": "DIAGNOSIS + REPLAY (separate from live decisions)", "funnel": funnel, "table": table, "replay": replay, "conversion": conv, "history_best": best, "buy_score_need": need, "buy_feasibility": feas,
       "rule_trial": watch.PROMOTION, "expiry_rule": "15:00 ET on the 2nd counted session day of the event (the last entry time), never after Fri 18 Dec (pilot last day)"}
print(json.dumps({k: v for k, v in out.items() if k != "table"}, indent=1, default=str))
Path(__file__).resolve().parent.parent.joinpath("docs", "watchlist_diagnosis_2026-12-11.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
if "--write" in sys.argv:
    c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,now()::text) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", ("watchlist_diagnosis", json.dumps(out, default=str)))
    cur = c.execute("SELECT value FROM engine_state WHERE key='watchlist'").fetchone()
    existing = json.loads(cur[0]) if cur else {}
    for k, v in wl_entries.items():
        existing.setdefault(k, v)
    c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,now()::text) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", ("watchlist", json.dumps(existing)))
    c.commit()
    print("written", len(existing))
