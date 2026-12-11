"""Persistent live worker: news polling -> decision pipeline -> shadow/paper positions -> exit management.

All external I/O goes through injectable callables so the whole loop is testable without network or broker.
Orders can only leave this process through execution.may_submit (mode gate + safety) and the paper-only broker adapter.
News text is untrusted DATA: it is only ever fed to deterministic regex rules, never to an LLM with tool access.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from anchorline.common import alpaca_headers, get_json

from . import brain, decision, execution, safety, store
from .broker import client_order_id

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
QUOTE_URL = "https://data.alpaca.markets/v2/stocks/{sym}/snapshot"
CAL_URL = "https://paper-api.alpaca.markets/v2/calendar"
POLL_S = 30


# ------------------------------------------------------------------ live data (network)
def fetch_news(symbols, since_iso, limit=50):
    out, tok = [], None
    for _ in range(5):
        p = {"symbols": ",".join(symbols), "start": since_iso, "limit": limit, "sort": "asc", "include_content": "false"}
        if tok:
            p["page_token"] = tok
        j = get_json(NEWS_URL, p, alpaca_headers())
        out += j.get("news", [])
        tok = j.get("next_page_token")
        if not tok:
            break
    return out


def fetch_quote(sym):
    """Returns {price, bid, ask, spread_pct, data_age_s, prev_close, halted} or None (missing data is never zero)."""
    # Free Alpaca plans may not query recent SIP data (HTTP 403); IEX works. Set ALPACA_DATA_FEED=sip on a paid plan.
    j = get_json(QUOTE_URL.format(sym=sym), {"feed": os.getenv("ALPACA_DATA_FEED", "iex")}, alpaca_headers())
    q, t, pb = j.get("latestQuote") or {}, j.get("latestTrade") or {}, j.get("prevDailyBar") or {}
    bid, ask, px = q.get("bp"), q.get("ap"), t.get("p")
    if not (bid and ask and px):
        return None
    ts = pd.Timestamp(t.get("t"))
    age = (pd.Timestamp.now(tz="UTC") - ts).total_seconds()
    return {"price": float(ask), "last": float(px), "bid": float(bid), "ask": float(ask), "spread_pct": (ask - bid) / ((ask + bid) / 2),
            "data_age_s": age, "prev_close": pb.get("c"), "halted": False}


def trading_days_after(start: datetime, n: int) -> str:
    """Close of the n-th trading day after `start`, using the Alpaca market calendar (holidays/half-days honoured)."""
    d0 = start.astimezone(timezone.utc).date()
    cal = get_json(CAL_URL, {"start": str(d0), "end": str(d0 + timedelta(days=14))}, alpaca_headers())
    days = [c for c in cal if c["date"] >= str(d0)]
    # entry day counts as day 1 if it is a session still open; deadline = close of the n-th session including entry day
    c = days[n - 1]
    return datetime.fromisoformat(f"{c['date']}T{c['close']}:00").replace(tzinfo=timezone(timedelta(hours=-5))).astimezone(timezone.utc).isoformat()


# ------------------------------------------------------------------ worker
class Worker:
    def __init__(self, universe, news_fn=fetch_news, quote_fn=fetch_quote, deadline_fn=trading_days_after, broker=None, clock=None, advisor=None, trading_open=None):
        self.universe, self.news_fn, self.quote_fn, self.deadline_fn, self.broker = list(universe), news_fn, quote_fn, deadline_fn, broker
        self.advisor = advisor  # callable(journey)->dict, advisory only (see gemini_advisor)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.trading_open = trading_open   # None = always (local worker); the cloud poller passes the exchange-calendar gate so news ingestion never depends on it
        self.lease = None  # set by main() so unit tests and local one-off use never need Supabase

    # ---- portfolio view from local positions
    def portfolio(self) -> safety.Portfolio:
        rows = store.q("SELECT * FROM positions WHERE status='open' AND kind IN ('shadow','engineering_test','strategy_paper')")
        uni = decision.DATA.universe().set_index("symbol")
        pos = []
        for r in rows:
            val = (r["last_price"] or r["entry_price"]) * r["qty"]
            sector = uni.loc[r["symbol"], "sector"] if r["symbol"] in uni.index else "?"
            pos.append({"symbol": r["symbol"], "sector": sector, "value": val, "stop_pct": 1 - r["stop_price"] / r["entry_price"]})
        start = safety.SAFETY_LOCKED["starting_capital"]
        realised = sum(r["pnl"] or 0 for r in store.q("SELECT pnl FROM positions WHERE status='closed' AND kind!='engineering_test'"))
        eq = start + realised
        day0 = store.state_get("day_start_equity", {"date": None, "equity": eq})
        today = self.clock().astimezone(timezone(timedelta(hours=-5))).date().isoformat()
        if day0["date"] != today:
            day0 = {"date": today, "equity": eq}
            store.state_set("day_start_equity", day0)
        return safety.Portfolio(equity=eq, cash=eq - sum(p["value"] for p in pos), day_start_equity=day0["equity"], positions=pos,
                                kill_switch=execution.kill_switch_on())

    # ---- ingestion
    def poll_news(self) -> int:
        cursor = store.state_get("news_cursor") or (self.clock() - timedelta(minutes=15)).isoformat()
        try:
            arts = self.news_fn(self.universe, cursor)
            store.ex("INSERT INTO ingestion_log(ts,source,ok,rows,detail) VALUES(?,?,?,?,?)", (store.now(), "alpaca_news", 1, len(arts), None))
        except Exception as e:
            store.log_error("alpaca_news", type(e).__name__)  # never log provider text (may contain credentials)
            store.ex("INSERT INTO ingestion_log(ts,source,ok,rows,detail) VALUES(?,?,?,?,?)", (store.now(), "alpaca_news", 0, 0, type(e).__name__))
            store.state_set("last_poll", {"ts": store.now(), "ok": False, "articles": 0, "new_events": 0, "error": type(e).__name__})
            return 0
        n = 0
        newest = cursor
        budget = float(os.getenv("ANCHORLINE_BUDGET_S", "0") or 0)   # cloud poller: stop taking new articles after this many seconds; the backlog drains on the next poll
        t_end = time.time() + budget if budget else None
        arts = sorted(arts, key=lambda x: x.get("created_at") or "")
        deferred = 0
        for i, a in enumerate(arts):
            if t_end and time.time() > t_end:
                deferred = len(arts) - i
                break
            newest = max(newest, a.get("created_at") or newest)
            for sym in [s for s in (a.get("symbols") or []) if s in self.universe]:
                if self.process_article({**a, "symbol": sym}):
                    n += 1
        store.state_set("news_cursor", newest)
        store.state_set("last_poll", {"ts": store.now(), "ok": True, "articles": len(arts), "new_events": n, "cursor": newest, "deferred_articles": deferred})
        return n

    def process_article(self, a: dict) -> bool:
        eid = f"NEWS-{a['id']}-{a['symbol']}"
        if store.q("SELECT 1 FROM news_events WHERE event_id=?", (eid,)):
            return False  # duplicate delivery
        a = {**a, "id": f"{a['id']}-{a['symbol']}", "source": a.get("source") or a.get("author")}
        cfg = brain.active()
        market = None
        try:
            market = self.quote_fn(a["symbol"])
        except Exception as e:
            store.log_error("quote", type(e).__name__)
        port = self.portfolio()
        if market is None:
            j = decision._finish({"config_version": cfg.get("_version"), "event_id": eid, "symbol": a["symbol"],
                                  "stage1": decision.classify_one(a)}, "BLOCKED_MISSING_DATA", "live quote unavailable", "stage2")
        else:
            j = decision.run_pipeline(a, market, port, cfg)
        j["event_id"] = eid
        # advisory second opinion only for events that survived stage 1 (saves quota); it can never change j["status"]
        if self.advisor and j.get("final_stage") != "stage1" and j["status"] in ("QUALIFIED", "WAITING_CONFIRMATION", "WATCHLIST", "REJECTED_NEGATIVE_EXPECTANCY", "REJECTED_RISK"):
            j["gemini"] = self.advisor(j)
        defer = j["status"] == "QUALIFIED" and self.trading_open is not None and not self.trading_open()
        if defer:   # trading decisions are gated apart from ingestion: the event is stored and classified, but no simulated entry outside the session
            j["execution"] = {"mode": execution.get_mode(), "allowed": False, "reasons": ["regular session closed: simulated entry not placed (event still recorded)"]}
        self._store(a, j)
        if j["status"] == "QUALIFIED" and not defer:
            self.act(j, market, port, cfg)
        return True

    def _store(self, a, j):
        s1 = j.get("stage1", {})
        store.ex("INSERT OR REPLACE INTO news_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (j["event_id"], str(a["id"]), a["symbol"], a.get("headline"), a.get("source"), a.get("url"), a.get("created_at"), store.now(),
                  s1.get("category"), s1.get("subcategory"), s1.get("sentiment"), s1.get("credibility"), s1.get("materiality"),
                  s1.get("classification_confidence"), s1.get("news_score"), j.get("final_stage"), j["status"], s1.get("decision"),
                  j.get("config_version"), json.dumps(j, default=str)))

    # ---- action: shadow position always (modes B/C/D); broker order only via the choke point
    def act(self, j, market, port, cfg):
        s4 = j["stage4"]
        qty, px = s4["sizing"]["shares"], market["price"]
        if qty <= 0:
            return
        deadline = self.deadline_fn(self.clock(), safety.SAFETY_LOCKED["max_hold_trading_days"])
        notional = qty * px
        allowed, kind, reasons = execution.may_submit(j, s4["safety_violations"], j["config_version"], notional)
        j["execution"] = {"mode": execution.get_mode(), "allowed": allowed, "reasons": reasons}
        coid = None
        if allowed and self.broker is not None:
            try:
                coid = client_order_id(kind, j["event_id"], j["symbol"], "buy")
                self.broker.submit_buy(j["symbol"], qty, coid, kind)  # no blind retry inside; unknown state is reconciled
                store.ex("INSERT OR IGNORE INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,last_price_time,client_order_id)"
                         " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (j["event_id"], j["symbol"], execution.get_mode(), kind, "open", qty, px, store.now(),
                                                                 s4["target_price"], s4["stop_price"], deadline, px, store.now(), coid))
            except Exception as e:
                store.log_error("broker", type(e).__name__)
                j["execution"]["error"] = type(e).__name__
        else:
            store.ex("INSERT OR IGNORE INTO positions(event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,last_price_time,client_order_id)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (j["event_id"], j["symbol"], execution.get_mode(), "shadow", "open", qty, px, store.now(),
                                                             s4["target_price"], s4["stop_price"], deadline, px, store.now(), f"shadow-{j['event_id']}"))
        store.ex("UPDATE news_events SET journey=? WHERE event_id=?", (json.dumps(j, default=str), j["event_id"]))

    # ---- exits (deterministic; never LLM-driven)
    def manage_exits(self) -> int:
        closed = 0
        now = self.clock()
        for p in store.q("SELECT * FROM positions WHERE status='open'"):
            try:
                m = self.quote_fn(p["symbol"])
            except Exception as e:
                store.log_error("quote", type(e).__name__)
                m = None
            reason = None
            px = p["last_price"]
            if m:
                px = m["bid"]  # exit at the bid (conservative)
                store.ex("UPDATE positions SET last_price=?, last_price_time=? WHERE id=?", (px, store.now(), p["id"]))
                if px <= p["stop_price"]:
                    reason = "stop"
                elif px >= p["target_price"]:
                    reason = "target"
            if not reason and p["deadline"] and now >= datetime.fromisoformat(p["deadline"]):
                reason = "max_hold_3_trading_days"
            if not reason:
                continue
            if m is None and reason != "max_hold_3_trading_days":
                continue
            if p["kind"] != "shadow" and self.broker is not None:
                try:
                    self.broker.close_position(p["symbol"])
                except Exception as e:
                    store.log_error("broker", type(e).__name__)
                    continue
            pnl = (px - p["entry_price"]) * p["qty"]
            store.ex("UPDATE positions SET status='closed', exit_price=?, exit_time=?, exit_reason=?, pnl=? WHERE id=?", (px, store.now(), reason, pnl, p["id"]))
            closed += 1
        return closed

    def check_kill_switch(self):
        port = self.portfolio()
        why = safety.should_trip_kill_switch(port)
        if why and not execution.kill_switch_on():
            execution.set_kill_switch(True, why, actor="system")
        return why

    def tick(self):
        from . import cloud_sync, daily_report
        if self.lease is not None and not self.lease.acquire():
            # another worker owns production: idle (never touch state), but make the reason visible locally
            return {"idle": True, "reason": "lease held by another worker", "lease_error": self.lease.last_error}
        n = self.poll_news()
        c = self.manage_exits()
        why = self.check_kill_switch()
        rec = None
        if self.broker is not None and execution.get_mode() in ("C", "D"):
            try:
                rec = self.broker.reconcile([dict(r) for r in store.q("SELECT * FROM positions WHERE status='open' AND kind!='shadow'")])
                if rec and not rec.get("ok"):
                    execution.set_kill_switch(True, f"reconciliation mismatch: {rec.get('position_differences')} unknown orders: {rec.get('unknown_orders')}", actor="system")
            except Exception as e:
                store.log_error("reconcile", type(e).__name__)
        made = daily_report.maybe_run()
        self.write_heartbeat(n, c, why)
        res = cloud_sync.try_push()
        if cloud_sync.enabled():
            store.state_set("last_sync", {"ts": store.now(), "ok": res is not None, "rows": sum(res.values()) if res else 0})
        return {"new_events": n, "closed": c, "kill_switch_reason": why, "reports_made": made}

    def write_heartbeat(self, n, c, why):
        from . import daily_report, lease
        lp, ls = store.state_get("last_poll") or {}, store.state_get("last_sync") or {}
        rep = store.q("SELECT MAX(generated_at) g FROM daily_reports")
        detail = {"new_events": n, "closed": c, "kill_switch": bool(why) or execution.kill_switch_on(), "mode": execution.get_mode(),
                  "owner": lease.owner_id(), "last_poll_at": lp.get("ts"), "last_poll_ok": lp.get("ok"), "last_poll_articles": lp.get("articles"),
                  "last_sync_at": ls.get("ts"), "last_sync_ok": ls.get("ok"), "last_report_at": rep[0]["g"] if rep else None,
                  "next_report_ist": daily_report.next_report_time().isoformat(),
                  "interval_s": int(os.getenv("ANCHORLINE_INTERVAL_S", POLL_S)), "run_id": os.getenv("POLL_ID") or os.getenv("GITHUB_RUN_ID"), "trigger": os.getenv("POLL_TRIGGER")}
        store.ex("INSERT OR REPLACE INTO worker_heartbeat(id,ts,detail) VALUES(1,?,?)", (store.now(), json.dumps(detail)))

    def run(self, stop=lambda: False):
        brain.ensure_initialised()
        while not stop():
            try:
                self.tick()
            except Exception as e:  # the loop must survive; the error is recorded without payload
                store.log_error("worker", type(e).__name__)
            for _ in range(POLL_S):   # sleep in 1 s steps so a stop request (SIGTERM on redeploy) is honoured within a second
                if stop():
                    break
                time.sleep(1)
        if self.lease is not None:
            self.lease.release()
        try:
            store.db().execute("PRAGMA wal_checkpoint(TRUNCATE)")   # leave a single consistent database file on the disk
        except Exception:
            pass


def main():
    from dotenv import load_dotenv
    from pathlib import Path
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    from . import broker as B
    brain.ensure_initialised()
    uni = list(decision.DATA.universe().symbol)
    br = None
    if execution.get_mode() in ("C", "D"):
        br = B.AlpacaPaperBroker()
        br.verify_account()
    from . import gemini_advisor
    import signal
    from . import lease
    stopping = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.append(1))
    w = Worker(uni, broker=br, advisor=gemini_advisor.advise if gemini_advisor.enabled() else None)
    w.lease = lease.Lease()
    w.run(stop=lambda: bool(stopping))


if __name__ == "__main__":
    main()
