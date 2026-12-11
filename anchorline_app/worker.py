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

from . import brain, decision, execution, safety, store, watch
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


def calendar_deadline(start: datetime, n: int) -> str:
    """Exit-submission time from the local exchange calendar (see mktcal.sell_by): entry day counts as day 1 when entered before its close."""
    from . import mktcal
    return mktcal.sell_by(start, n).isoformat()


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
    def __init__(self, universe, news_fn=fetch_news, quote_fn=fetch_quote, deadline_fn=calendar_deadline, broker=None, clock=None, advisor=None, trading_open=None, after_broker=None):
        self.universe, self.news_fn, self.quote_fn, self.deadline_fn, self.broker = list(universe), news_fn, quote_fn, deadline_fn, broker
        self.advisor = advisor  # callable(journey)->dict, advisory only (see gemini_advisor)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.trading_open = trading_open   # None = always (local worker); the cloud poller passes the exchange-calendar gate so news ingestion never depends on it
        self.after_broker = after_broker   # cloud runner: push orders/positions right after any broker call so a killed run cannot lose them
        self.state_verified = True
        self.lease = None  # set by main() so unit tests and local one-off use never need Supabase

    # ---- portfolio view from local positions
    def portfolio(self) -> safety.Portfolio:
        rows = store.q("SELECT * FROM positions WHERE status IN ('open','closing','pending_entry') AND kind IN ('shadow','engineering_test','strategy_paper')")
        uni = decision.DATA.universe().set_index("symbol")
        pos, pend = [], []
        for r in rows:
            val = (r["last_price"] or r["entry_price"]) * r["qty"]
            sector = uni.loc[r["symbol"], "sector"] if r["symbol"] in uni.index else "?"
            item = {"symbol": r["symbol"], "sector": sector, "value": val, "stop_pct": 1 - r["stop_price"] / r["entry_price"]}
            (pend if r["status"] == "pending_entry" else pos).append(item)   # pending buys count against cash and the 10% cap before they fill
        start = safety.SAFETY_LOCKED["starting_capital"]
        realised = sum(r["pnl"] or 0 for r in store.q("SELECT pnl FROM positions WHERE status='closed' AND kind!='engineering_test'"))
        eq = start + realised
        day0 = store.state_get("day_start_equity", {"date": None, "equity": eq})
        today = self.clock().astimezone(timezone(timedelta(hours=-5))).date().isoformat()
        if day0["date"] != today:
            day0 = {"date": today, "equity": eq}
            store.state_set("day_start_equity", day0)
        return safety.Portfolio(equity=eq, cash=eq - sum(p["value"] for p in pos), day_start_equity=day0["equity"], positions=pos, pending=pend,
                                kill_switch=execution.kill_switch_on(), state_verified=self.state_verified)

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
        try:
            watch.register(store, j, a, store.now())          # WATCHLIST events get an explicit unresolved condition, next check and expiry
        except Exception as e:
            store.log_error("watch_register", type(e).__name__)
        if j["status"] == "QUALIFIED" and not defer:
            self.act(j, market, port, cfg)
        return True

    # ---- watchlist: WATCH -> RECHECK -> RISK -> BUY or SKIP. Runs on every market-hours poll, including polls with zero new articles.
    def recheck_watchlist(self) -> dict:
        wl = watch.load(store)
        out = {"open": 0, "checked": 0, "promoted": 0, "reached_risk": 0, "bought": 0, "skipped": 0, "expired": 0}
        if not wl:
            return out
        now = self.clock()
        now_iso = now.isoformat()
        cfg = brain.active()
        dirty = False
        for eid, e in wl.items():
            if e["state"] not in watch.OPEN_STATES:
                continue
            out["open"] += 1
            if now >= datetime.fromisoformat(e["expiry"]):
                watch.conclude(e, "EXPIRED", f"Expired at {e['expiry']}: the condition did not clear while an entry was still possible.", now_iso)
                out["expired"] += 1
                dirty = True
                continue
            try:
                market = self.quote_fn(e["symbol"])
            except Exception as ex_:
                store.log_error("quote", type(ex_).__name__)
                market = None
            e["last_check"], e["state"] = now_iso, "RECHECK"
            dirty = True
            if market is None:
                self._note_check(e, now_iso, "no live quote; nothing changed", None)
                continue
            a = {**e["article"], "decision_time": now_iso}
            j = decision.run_pipeline(a, market, self.portfolio(), cfg, promotion=watch.PROMOTION, score_cap={"event_score": e["original"]["event_score"]})
            j["event_id"] = eid
            fp = watch.fingerprint(j)
            out["checked"] += 1
            s2 = j.get("stage2") or {}
            cs = s2.get("comparable") or {}
            promoted = bool(s2.get("promotion"))
            out["promoted"] += promoted
            reached_risk = bool(j.get("stage3"))
            out["reached_risk"] += reached_risk
            pend = watch.pending_fact(j)
            if j["status"] == "QUALIFIED":
                if self.trading_open is not None and not self.trading_open():
                    e["waiting_for"] = [{"text": "the regular session to open (it passed Risk and Buy; no entry outside the session)", "blockers": []}]
                else:
                    j["original_decision"] = {"status": e["original"]["status"], "reason": e["original"]["reason"], "kept": "the original decision row is unchanged"}
                    j["recheck_of"] = eid
                    self.act(j, market, self.portfolio(), cfg)
                    watch.conclude(e, "BUY", f"Promoted at {now_iso}: passed the matrix trial rule, expected net return, Risk and Buy; entry recorded.", now_iso)
                    out["bought"] += 1
            elif cs.get("exp_net") is not None and cs["exp_net"] <= 0 and not pend:
                watch.conclude(e, "SKIP", f"Skip: no positive historical return after costs ({watch._pct(cs['exp_net'])}% from {cs['n']} similar past events, group {cs.get('group')}). Nothing pending could change the comparison group.", now_iso)
                out["skipped"] += 1
            else:
                blockers = watch.blockers(j) or [{"rule": j.get("final_stage"), "actual": j.get("reason"), "required": "", "change": ""}]
                e["blockers"] = blockers
                e["waiting_for"] = [{"text": pend or ("; ".join(f"{b['rule']}: {b['actual']}" for b in blockers)[:240] if not promoted else f"{j.get('reason')}"), "blockers": blockers}]
            self._note_check(e, now_iso, j.get("reason"), fp)
        if dirty:
            watch.save(store, wl)
        return out

    @staticmethod
    def _note_check(e, now_iso, outcome, fp):
        ck = e.setdefault("checks", [])
        if ck and ck[-1].get("fingerprint") == fp and ck[-1].get("outcome") == outcome:
            ck[-1]["repeats"] = ck[-1].get("repeats", 1) + 1       # identical inputs: counted once, nothing improved, no new order
            ck[-1]["last"] = now_iso
        else:
            ck.append({"ts": now_iso, "last": now_iso, "fingerprint": fp, "outcome": outcome, "repeats": 1})
        del ck[:-30]

    def _store(self, a, j):
        s1 = j.get("stage1", {})
        store.ex("INSERT OR REPLACE INTO news_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (j["event_id"], str(a["id"]), a["symbol"], a.get("headline"), a.get("source"), a.get("url"), a.get("created_at"), store.now(),
                  s1.get("category"), s1.get("subcategory"), s1.get("sentiment"), s1.get("credibility"), s1.get("materiality"),
                  s1.get("classification_confidence"), s1.get("news_score"), j.get("final_stage"), j["status"], s1.get("decision"),
                  j.get("config_version"), json.dumps(j, default=str)))

    # ---- action: shadow position in mode B; broker (Alpaca PAPER) order only via the execution choke point in modes C/D/P
    POS_COLS = "event_id,symbol,mode,kind,status,qty,entry_price,entry_time,target_price,stop_price,deadline,last_price,last_price_time,client_order_id"

    def _broker_event(self):
        if self.after_broker:
            try:
                self.after_broker()
            except Exception as e:       # a failed checkpoint push must never hide the broker action that already happened
                store.log_error("checkpoint_push", type(e).__name__)

    def act(self, j, market, port, cfg):
        s4 = j["stage4"]
        qty, px = s4["sizing"]["shares"], market["price"]
        if qty <= 0:
            return
        mode = execution.get_mode()
        notional = qty * px
        allowed, kind, reasons = execution.may_submit(j, s4["safety_violations"], j["config_version"], notional)
        ov = store.state_get("overrides") or {}          # authorised committee instructions (tightening only): applied to decisions made AFTER they took effect
        if ov.get("paused"):
            allowed, reasons = False, reasons + ["new buys are paused by a committee instruction"]
        if ov.get("min_news_score") and (j.get("stage1") or {}).get("news_score", 0) < ov["min_news_score"]:
            allowed, reasons = False, reasons + [f"news score below the committee minimum {ov['min_news_score']}"]
        if ov.get("max_position_pct") and allowed:
            cap_qty = int((ov["max_position_pct"] / 100.0) * port.equity // px)
            if cap_qty < qty:
                qty = max(cap_qty, 0)
                j["execution"] = {"capped_by_instruction": ov["max_position_pct"]}
                if qty <= 0:
                    allowed, reasons = False, reasons + ["position cap leaves room for no shares"]
        j["execution"] = {**j.get("execution", {}), "mode": mode, "allowed": allowed, "reasons": reasons, "overrides_in_force": ov or None}
        now = self.clock()
        if allowed and self.broker is not None:
            coid = client_order_id(kind, j["event_id"], j["symbol"], "buy")
            try:
                res = self.broker.submit_buy(j["symbol"], qty, coid, kind)  # idempotent; an unknown state is looked up, never re-sent
                st = str(res.get("status") or "")
                j["execution"].update({"client_order_id": coid, "order_status": st, "broker_order_id": res.get("broker_order_id")})
                if st.upper() not in ("REJECTED", "CANCELED", "CANCELLED", "EXPIRED"):
                    store.ex("INSERT OR IGNORE INTO positions(%s) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)" % self.POS_COLS,
                             (j["event_id"], j["symbol"], mode, kind, "pending_entry", qty, px, store.now(), s4["target_price"], s4["stop_price"], None, px, store.now(), coid))
                    store.ex("UPDATE positions SET broker_order_id=? WHERE client_order_id=?", (res.get("broker_order_id"), coid))
            except Exception as e:
                store.log_error("broker", type(e).__name__)
                j["execution"]["error"] = type(e).__name__
            self._broker_event()
            self.sync_orders()
        elif mode == "B":
            deadline = self.deadline_fn(now, min(safety.SAFETY_LOCKED["max_hold_trading_days"], int(ov.get("max_hold_days") or 3)))
            store.ex("INSERT OR IGNORE INTO positions(%s) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)" % self.POS_COLS,
                     (j["event_id"], j["symbol"], mode, "shadow", "open", qty, px, store.now(), s4["target_price"], s4["stop_price"], deadline, px, store.now(), f"shadow-{j['event_id']}"))
        store.ex("UPDATE news_events SET journey=? WHERE event_id=?", (json.dumps(j, default=str), j["event_id"]))

    # ---- broker order lifecycle: entries become positions only when Alpaca confirms a fill; exits close only on a confirmed sell fill
    def _exit_coid(self, p):
        """Deterministic sell id per attempt: <entry id>-S<k>. A terminal unfilled earlier attempt moves on to k+1; anything else is reused (never a second live sell)."""
        for k in range(1, 6):
            c = f"{p['client_order_id']}-S{k}"
            r = store.q("SELECT status, filled_qty FROM orders WHERE client_order_id=?", (c,))
            if not r:
                return c, False
            if str(r[0]["status"]).lower() in ("rejected", "canceled", "cancelled", "expired") and not (r[0]["filled_qty"] or 0):
                continue
            return c, True
        return None, True

    def sync_orders(self) -> int:
        if self.broker is None:
            return 0
        changed = 0
        for p in store.q("SELECT * FROM positions WHERE kind!='shadow' AND status IN ('pending_entry','closing')"):
            if p["status"] == "pending_entry":
                coid = p["client_order_id"]
            else:
                coid, _ = self._exit_coid({**dict(p)})
                k = 1
                while True:        # the live (latest) sell attempt
                    c = f"{p['client_order_id']}-S{k}"
                    if not store.q("SELECT 1 FROM orders WHERE client_order_id=?", (c,)):
                        break
                    coid, k = c, k + 1
            try:
                o = self.broker.refresh_order(coid)
            except Exception as e:
                store.log_error("broker_refresh", type(e).__name__)
                continue
            st, fq, fp = str(o.get("status") or "").lower(), float(o.get("filled_qty") or 0), o.get("filled_avg_price")
            fat = o.get("filled_at") or store.now()
            terminal = st in ("filled", "canceled", "cancelled", "expired", "rejected", "done_for_day")
            if p["status"] == "pending_entry":
                if st == "filled" or (terminal and fq > 0):
                    store.ex("UPDATE positions SET status='open', qty=?, entry_price=?, entry_time=?, last_price=?, last_price_time=?, deadline=?, broker_order_id=? WHERE id=?",
                             (fq, fp or p["entry_price"], fat, fp or p["entry_price"], store.now(), self.deadline_fn(datetime.fromisoformat(str(fat).replace("Z", "+00:00")), safety.SAFETY_LOCKED["max_hold_trading_days"]),
                              o.get("broker_order_id"), p["id"]))
                    changed += 1
                elif terminal:      # rejected / cancelled / expired with nothing filled: not a trade
                    store.ex("UPDATE positions SET status='cancelled', exit_reason=? WHERE id=?", (f"entry order {st} with no fill", p["id"]))
                    changed += 1
            else:
                if st == "filled" or (terminal and fq >= (p["qty"] or 0) > 0):
                    px = fp or p["last_price"]
                    store.ex("UPDATE positions SET status='closed', exit_price=?, exit_time=?, pnl=? WHERE id=?", (px, fat, (px - p["entry_price"]) * p["qty"], p["id"]))
                    changed += 1
                elif terminal and fq > 0:       # partial sell then the day order ended: the rest stays open and is sold again
                    store.ex("UPDATE positions SET status='open', qty=? WHERE id=?", (p["qty"] - fq, p["id"]))
                    changed += 1
                elif terminal:                  # sell not filled: back to open, a new attempt is made on the next pass
                    store.ex("UPDATE positions SET status='open' WHERE id=?", (p["id"],))
                    changed += 1
        return changed

    # ---- exits (deterministic; never LLM-driven)
    def manage_exits(self) -> int:
        closed = 0
        self.sync_orders()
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
            if p["kind"] != "shadow":
                if self.broker is None:
                    continue
                if self.trading_open is not None and not self.trading_open():
                    continue                     # exits are sent only in the session; the position stays open and the overdue flag shows on the dashboard
                coid, exists = self._exit_coid({**dict(p)})
                if coid is None:
                    store.log_error("broker", "exit_attempts_exhausted")
                    continue
                try:
                    res = self.broker.submit_sell(p["symbol"], p["qty"], coid, p["kind"])
                    store.ex("UPDATE positions SET status='closing', exit_reason=? WHERE id=?", (reason, p["id"]))
                    if str(res.get("status") or "").upper() == "REJECTED":
                        store.ex("UPDATE positions SET status='open' WHERE id=?", (p["id"],))
                except Exception as e:
                    store.log_error("broker", type(e).__name__)
                    store.ex("UPDATE positions SET status='closing', exit_reason=? WHERE id=?", (reason, p["id"]))   # unknown: look it up next pass, never re-send
                self._broker_event()
                continue
            pnl = (px - p["entry_price"]) * p["qty"]
            store.ex("UPDATE positions SET status='closed', exit_price=?, exit_time=?, exit_reason=?, pnl=? WHERE id=?", (px, store.now(), reason, pnl, p["id"]))
            closed += 1
        closed += self.sync_orders()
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
        try:
            self.recheck_watchlist()
        except Exception as e:
            store.log_error("watch_recheck", type(e).__name__)
        why = self.check_kill_switch()
        rec = None
        if self.broker is not None and execution.get_mode() in ("C", "D", "P"):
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
    if execution.get_mode() in ("C", "D", "P"):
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
