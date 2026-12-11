"""PRE-PILOT PAPER EXECUTION TEST (engineering test, excluded from pilot performance and from the 20-trade count).

  python scripts/paper_exec_test.py --plan                      read-only: shows the exact orders and the account state; places nothing
  python scripts/paper_exec_test.py --execute --confirm "PLACE PAPER TEST ORDER"
                                                                BUY 1 share, wait for the fill, SELL 1 share, wait for the fill, reconcile, record

Alpaca PAPER endpoint only (the adapter refuses any other host). Records go to the same orders/positions tables with kind='engineering_test',
mode 'C', which every performance, cycle-count and exposure figure excludes."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ANCHORLINE_DB", str(Path(os.environ.get("TEMP", ".")) / "anchorline_exec_test.db"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
SYMBOL, QTY = "AAPL", 1
PHRASE = "PLACE PAPER TEST ORDER"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--confirm", default="")
    a = ap.parse_args()
    from anchorline_app import broker as B, mktcal, store
    from anchorline_app.worker import fetch_quote
    store.reset(Path(os.environ["ANCHORLINE_DB"])) if Path(os.environ["ANCHORLINE_DB"]).exists() and Path(os.environ["ANCHORLINE_DB"]).stat().st_size == 0 else None
    b = B.AlpacaPaperBroker()
    acct = b.verify_account()
    w = mktcal.windows()
    q = fetch_quote(SYMBOL)
    coid_b, coid_s = f"AL-ENG-TEST-{SYMBOL}-{time.strftime('%Y%m%d')}-B", f"AL-ENG-TEST-{SYMBOL}-{time.strftime('%Y%m%d')}-S"
    plan = {"endpoint": b.base, "account_suffix": acct["account_suffix"], "account_status": acct["status"], "equity": acct["equity"], "cash": acct["cash"],
            "session_open_now": w["trading"], "quote": {k: q[k] for k in ("bid", "ask", "last")} if q else None,
            "orders": [{"side": "buy", "symbol": SYMBOL, "qty": QTY, "type": "market", "time_in_force": "day", "client_order_id": coid_b},
                       {"side": "sell", "symbol": SYMBOL, "qty": QTY, "type": "market", "time_in_force": "day", "client_order_id": coid_s}],
            "max_cost_usd": round(q["ask"] * QTY, 2) if q else None, "label": "ENGINEERING TEST - not part of pilot performance, not one of the 20 trades"}
    print(json.dumps(plan, indent=1))
    if not a.execute:
        return 0
    if a.confirm != PHRASE:
        print("refused: --confirm must equal the exact phrase", PHRASE)
        return 2
    if not w["trading"]:
        print("market closed: nothing placed (a market-hours fill is still required)")
        return 3
    out = {}
    out["buy"] = b.submit_buy(SYMBOL, QTY, coid_b, "engineering_test")
    for _ in range(30):
        o = b.refresh_order(coid_b)
        if str(o.get("status")).lower() == "filled":
            break
        time.sleep(2)
    out["buy_final"] = o
    if str(o.get("status")).lower() != "filled":
        print(json.dumps(out, default=str))
        print("buy not filled; NOT selling; investigate")
        return 4
    out["sell"] = b.submit_sell(SYMBOL, QTY, coid_s, "engineering_test")
    for _ in range(30):
        o2 = b.refresh_order(coid_s)
        if str(o2.get("status")).lower() == "filled":
            break
        time.sleep(2)
    out["sell_final"] = o2
    pnl = ((o2.get("filled_avg_price") or 0) - (o.get("filled_avg_price") or 0)) * QTY
    store.ex("INSERT OR IGNORE INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,exit_price,exit_time,exit_reason,pnl,client_order_id,broker_order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             ("ENG-TEST", SYMBOL, "C", "engineering_test", "closed", QTY, o.get("filled_avg_price"), o.get("filled_at"), o2.get("filled_avg_price"), o2.get("filled_at"), "engineering_test_round_trip", pnl, coid_b, o.get("broker_order_id")))
    out["reconcile"] = b.reconcile([])
    red = lambda x: (x[:8] + "..." + x[-4:]) if isinstance(x, str) and len(x) > 14 else x
    print(json.dumps({"buy": {"status": o.get("status"), "filled_qty": o.get("filled_qty"), "avg_price": o.get("filled_avg_price"), "filled_at": o.get("filled_at"), "order_id": red(o.get("broker_order_id"))},
                      "sell": {"status": o2.get("status"), "filled_qty": o2.get("filled_qty"), "avg_price": o2.get("filled_avg_price"), "filled_at": o2.get("filled_at"), "order_id": red(o2.get("broker_order_id"))},
                      "round_trip_pnl_usd": round(pnl, 4), "reconcile_ok": out["reconcile"]["ok"], "position_differences": out["reconcile"]["position_differences"]}, indent=1, default=str))
    from anchorline_app import cloud_sync, pg
    if os.getenv("DATABASE_URL"):
        cloud_sync.push_all(connect=pg.connect, delta={t: None for t in cloud_sync.TABLES if t not in ("orders", "positions")})
        print("recorded in Supabase (kind=engineering_test)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
