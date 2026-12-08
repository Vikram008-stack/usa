"""Developer-only: builds a THROWAWAY database with clearly synthetic rows to check UI layout. Never use for the real app.db."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
out = Path(sys.argv[1])
os.environ["ANCHORLINE_DB"] = str(out)
if out.exists():
    out.unlink()
from anchorline_app import brain, decision, store, worker  # noqa: E402

store.reset(out)
brain.ensure_initialised()
now = datetime.now(timezone.utc)
uni = list(decision.DATA.universe().symbol)[:6]
heads = ["{} announces record share buyback program", "{} raises full-year guidance after strong quarter", "{} wins multi-year federal contract", "{} CEO resigns amid probe"]
news = [{"id": f"demo{i}", "symbols": [s], "headline": "[SYNTHETIC] " + heads[i % 4].format(s), "summary": "", "source": "demo", "url": "u", "created_at": (now - timedelta(minutes=i * 7)).isoformat()} for i, s in enumerate(uni * 3)]
q = lambda sym: {"price": 100.0, "last": 100.0, "bid": 99.95, "ask": 100.0, "spread_pct": 0.0005, "data_age_s": 1.0, "prev_close": 99.0, "halted": False}
w = worker.Worker(uni, news_fn=lambda s, c: news, quote_fn=q, deadline_fn=lambda a, n: (a + timedelta(days=3)).isoformat())
w.tick()
store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,client_order_id) VALUES('DEMO','AAA','B','shadow','open',10,100,?,110,95,?,101,'demo-open')", (store.now(), store.now()))
for i, pnl in enumerate([120, -40, 85, 60]):
    store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,exit_price,exit_time,exit_reason,pnl,client_order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (f"D{i}", "BBB", "B", "shadow", "closed", 10, 100, store.now(), 100 + pnl / 10, (now - timedelta(days=4 - i)).isoformat(), "target", pnl, f"demo-c{i}"))
eid = store.q("SELECT event_id FROM news_events LIMIT 1")[0]["event_id"]
j = json.loads(store.q("SELECT journey FROM news_events WHERE event_id=?", (eid,))[0]["journey"])
j.update({"status": "QUALIFIED", "reason": "SYNTHETIC LAYOUT TEST: standard allocation", "final_stage": "stage4",
          "stage2": {"company_score": 61.0, "company_parts": {"cq_growth": 70, "cq_margin": 55, "cq_leverage": None}, "distressed": False, "event_score": 66.0,
                     "event_parts": {"ev_impact": 70, "ev_surprise": 60, "ev_history": 66, "ev_persist": 50, "ev_market": 55}, "company_band": "Medium", "event_band": "Medium",
                     "matrix_decision": "Standard candidate", "comparable": {"n": 120, "exp_net": 0.0012, "ci_low": -0.001, "ci_high": 0.003},
                     "investment_score": 64.0, "priced_in": {"prev_close": 99.0, "first_executable_price": 100.0, "initial_gap": 0.0101}},
          "stage3": {"components": {}, "portfolio_risk": 0, "risk_score": 32, "class": "Low", "volatility": {"atr_pct": 0.021, "indicative_3d_vol": 0.036, "note": ""},
                     "liquidity": {"adv_usd": 250000000, "spread_pct": 0.0005}, "market": {}},
          "stage4": {"buy_score": 71, "buy_parts": {"news": 74, "investment": 64, "profit": 40, "risk_adjusted": 68, "entry": 80}, "action": "Standard", "allocation_pct": 0.05,
                     "sizing": {"limits": {"allocation_ceiling": 5000, "risk_budget": 3500, "liquidity_1pct_adv": 2500000}, "binding": "risk_budget", "size_usd": 3500, "shares": 35, "final_notional": 3500, "formula": ""},
                     "target_price": 106, "stop_price": 97, "strategy": "A", "safety_violations": []}})
store.ex("UPDATE news_events SET status='QUALIFIED', stage='stage4', journey=? WHERE event_id=?", (json.dumps(j), eid))
print("seeded", out, store.q("SELECT status, COUNT(*) n FROM news_events GROUP BY status"))
