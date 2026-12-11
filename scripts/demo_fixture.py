"""Builds a LOCAL demo database (not production) with ONE clearly labelled controlled-test record that shows the whole buy-to-sell lifecycle,
using the scripted MockBroker. It is a fixture, not an Alpaca fill; the real Alpaca paper test needs the user's approval (scripts/paper_exec_test.py).
Usage: python scripts/demo_fixture.py <db_path>"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
path = Path(sys.argv[1])
if path.exists():
    path.unlink()
os.environ["ANCHORLINE_DB"] = str(path)
os.environ["DATABASE_URL"] = ""
from anchorline_app import brain, store  # noqa: E402
from anchorline_app.broker import MockBroker  # noqa: E402

store.reset(path)
brain.ensure_initialised()
b = MockBroker()
b.sell_price = 340.9
ts = "2026-12-11T17:40:00+00:00"
store.ex("INSERT INTO news_events(event_id,article_id,symbol,headline,source,url,published_at,received_at,category,subcategory,sentiment,credibility,materiality,confidence,news_score,stage,status,decision,config_version,journey) "
         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
         ("ENG-TEST-DEMO", "demo", "AAPL", "CONTROLLED TEST (fixture, mock broker): one-share buy and sell to exercise the order lifecycle - not news", "engineering test", "https://example.com/controlled-test",
          ts, ts, "TEST", "lifecycle", "n/a", 1, 1, 1, 100, "stage4", "QUALIFIED", "TEST", 1,
          json.dumps({"status": "QUALIFIED", "reason": "Controlled test: exercises the order lifecycle; it is not a trading decision.", "stage1": {"news_score": 100, "category": "TEST"}, "stage4": {}})))
coid = "AL-ENG-DEMO-B"
b.submit_buy("AAPL", 1, coid, "engineering_test")
store.ex("UPDATE orders SET filled_avg_price=340.5, detail=? WHERE client_order_id=?", (json.dumps({"filled_at": "2026-12-11T17:41:03+00:00"}), coid))
b.submit_sell("AAPL", 1, coid + "-S1", "engineering_test")
store.ex("UPDATE orders SET detail=? WHERE client_order_id=?", (json.dumps({"filled_at": "2026-12-11T17:46:30+00:00"}), coid + "-S1"))
store.ex("INSERT INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,exit_price,exit_time,exit_reason,pnl,client_order_id,broker_order_id,deadline) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
         ("ENG-TEST-DEMO", "AAPL", "C", "engineering_test", "closed", 1, 340.5, "2026-12-11T17:41:03+00:00", 340.9, "2026-12-11T17:46:30+00:00", "engineering_test_round_trip", 0.4, coid, f"mock-{coid}", "2026-12-11T20:50:00+00:00"))
print("fixture ready", path)
