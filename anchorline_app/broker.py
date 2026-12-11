"""Alpaca PAPER execution adapter. Real-money endpoints are structurally unreachable.

 * Base URL is fixed to the paper host; any other host raises at construction time.
 * client_order_id is deterministic (idempotent): the same decision can never create two broker orders.
 * An order whose outcome is unknown is NEVER re-sent: the adapter looks it up by client_order_id and, if still
   unknown, marks it UNKNOWN and requires reconciliation / human review.
 * Credentials are read from the environment server-side and never logged or returned.
"""
import hashlib
import json
import os
from typing import Optional
from urllib.parse import urlparse

import requests

from . import store

PAPER_URL = "https://paper-api.alpaca.markets"
ALLOWED_HOSTS = {"paper-api.alpaca.markets"}
TERMINAL = {"filled", "canceled", "expired", "rejected", "done_for_day"}


class BrokerError(Exception):
    pass


class UnknownOrderState(BrokerError):
    pass


def client_order_id(kind: str, event_id: str, symbol: str, side: str = "buy") -> str:
    h = hashlib.sha1(f"{kind}|{event_id}|{symbol}|{side}".encode()).hexdigest()[:20]
    return f"AL-{kind[:3].upper()}-{h}"


class AlpacaPaperBroker:
    def __init__(self, base_url: str = None, session=None):
        base_url = (base_url or os.getenv("ALPACA_PAPER_BASE_URL") or PAPER_URL).rstrip("/")
        if urlparse(base_url).hostname not in ALLOWED_HOSTS:
            raise BrokerError("refusing to start: broker URL is not the Alpaca PAPER endpoint")
        self.base = base_url
        self.s = session or requests.Session()
        k, sec = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
        if not k or not sec:
            raise BrokerError("Alpaca credentials missing in server environment")
        self._h = {"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": sec}

    def _req(self, method, path, **kw):
        r = self.s.request(method, self.base + path, headers=self._h, timeout=20, **kw)
        return r

    # -------- account verification (paper only) ------------------------------------------------
    def verify_account(self) -> dict:
        r = self._req("GET", "/v2/account")
        if r.status_code != 200:
            raise BrokerError(f"account check failed (HTTP {r.status_code})")
        a = r.json()
        acct_no = str(a.get("account_number", ""))
        ok = a.get("status") == "ACTIVE" and not a.get("trading_blocked") and not a.get("account_blocked")
        return {"paper_endpoint": True, "status": a.get("status"), "account_suffix": acct_no[-4:], "trading_blocked": a.get("trading_blocked"),
                "equity": float(a.get("equity", 0)), "cash": float(a.get("cash", 0)), "buying_power": float(a.get("buying_power", 0)),
                "currency": a.get("currency"), "ok": bool(ok)}

    # -------- order lifecycle --------------------------------------------------------------------
    def submit_buy(self, symbol: str, qty: int, coid: str, kind: str, take_profit: float = None, stop_loss: float = None) -> dict:
        existing = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))
        if existing:                       # idempotency: never create a second order for the same decision
            return {**existing[0], "duplicate_prevented": True}
        body = {"symbol": symbol, "qty": str(int(qty)), "side": "buy", "type": "market", "time_in_force": "day", "client_order_id": coid}
        if take_profit and stop_loss:      # broker-side protective orders
            body.update({"order_class": "bracket", "take_profit": {"limit_price": f"{take_profit:.2f}"}, "stop_loss": {"stop_price": f"{stop_loss:.2f}"}})
        store.ex("INSERT INTO orders(client_order_id,symbol,side,qty,kind,status,submitted_at,updated_at,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                 (coid, symbol, "buy", qty, kind, "PENDING_SUBMIT", store.now(), store.now(), "recorded before sending"))
        try:
            r = self._req("POST", "/v2/orders", json=body)
        except (requests.Timeout, requests.ConnectionError) as e:
            return self._resolve_unknown(coid, f"transport error: {type(e).__name__}")
        if r.status_code in (200, 201):
            return self._record(coid, r.json())
        if r.status_code == 422 and "client_order_id" in r.text:
            return self._resolve_unknown(coid, "client_order_id already used at the broker (an earlier run sent it)")   # adopt that order; never create a second
        if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
            store.ex("UPDATE orders SET status='REJECTED', updated_at=?, detail=? WHERE client_order_id=?", (store.now(), r.text[:300], coid))
            return {"client_order_id": coid, "status": "REJECTED", "detail": r.text[:300]}
        return self._resolve_unknown(coid, f"HTTP {r.status_code}")      # 5xx / 408 / 429: outcome unknown

    def submit_sell(self, symbol: str, qty: float, coid: str, kind: str) -> dict:
        """Market sell of an existing long position (day order). Idempotent on the client order id, like submit_buy."""
        existing = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))
        if existing:
            return {**existing[0], "duplicate_prevented": True}
        body = {"symbol": symbol, "qty": str(int(qty)), "side": "sell", "type": "market", "time_in_force": "day", "client_order_id": coid}
        store.ex("INSERT INTO orders(client_order_id,symbol,side,qty,kind,status,submitted_at,updated_at,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                 (coid, symbol, "sell", qty, kind, "PENDING_SUBMIT", store.now(), store.now(), "recorded before sending"))
        try:
            r = self._req("POST", "/v2/orders", json=body)
        except (requests.Timeout, requests.ConnectionError) as e:
            return self._resolve_unknown(coid, f"transport error: {type(e).__name__}")
        if r.status_code in (200, 201):
            return self._record(coid, r.json())
        if r.status_code == 422 and "client_order_id" in r.text:
            return self._resolve_unknown(coid, "client_order_id already used at the broker")
        if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
            store.ex("UPDATE orders SET status='REJECTED', updated_at=?, detail=? WHERE client_order_id=?", (store.now(), r.text[:300], coid))
            return {"client_order_id": coid, "status": "REJECTED", "detail": r.text[:300]}
        return self._resolve_unknown(coid, f"HTTP {r.status_code}")

    def _record(self, coid, o):
        store.ex("UPDATE orders SET broker_order_id=?, status=?, updated_at=?, filled_qty=?, filled_avg_price=?, detail=? WHERE client_order_id=?",
                 (o.get("id"), o.get("status"), store.now(), float(o.get("filled_qty") or 0), float(o.get("filled_avg_price") or 0) if o.get("filled_avg_price") else None,
                  json.dumps({"broker_submitted_at": o.get("submitted_at"), "filled_at": o.get("filled_at"), "broker_status": o.get("status"),
                              "order_type": o.get("type"), "tif": o.get("time_in_force")}), coid))
        return {"client_order_id": coid, "broker_order_id": o.get("id"), "status": o.get("status"), "filled_qty": float(o.get("filled_qty") or 0),
                "filled_avg_price": float(o["filled_avg_price"]) if o.get("filled_avg_price") else None, "filled_at": o.get("filled_at")}

    def _resolve_unknown(self, coid, why):
        """Look the order up by client id. Never re-submit."""
        try:
            r = self._req("GET", "/v2/orders:by_client_order_id", params={"client_order_id": coid})
            if r.status_code == 200:
                return self._record(coid, r.json())
        except requests.RequestException:
            pass
        store.ex("UPDATE orders SET status='UNKNOWN', updated_at=?, detail=? WHERE client_order_id=?",
                 (store.now(), f"{why}; lookup inconclusive; manual reconciliation required; NOT retried", coid))
        raise UnknownOrderState(f"order {coid} state unknown; will not be retried automatically")

    def refresh_order(self, coid: str) -> dict:
        r = self._req("GET", "/v2/orders:by_client_order_id", params={"client_order_id": coid})
        if r.status_code == 200:
            return self._record(coid, r.json())
        if r.status_code == 404:
            return {"client_order_id": coid, "status": "NOT_FOUND_AT_BROKER"}
        raise BrokerError(f"order lookup failed (HTTP {r.status_code})")

    def cancel(self, broker_order_id: str) -> bool:
        return self._req("DELETE", f"/v2/orders/{broker_order_id}").status_code in (200, 204)

    def close_position(self, symbol: str) -> bool:
        return self._req("DELETE", f"/v2/positions/{symbol}").status_code in (200, 204)

    def positions(self) -> list:
        r = self._req("GET", "/v2/positions")
        if r.status_code != 200:
            raise BrokerError(f"positions failed (HTTP {r.status_code})")
        return r.json()

    def open_orders(self) -> list:
        r = self._req("GET", "/v2/orders", params={"status": "open", "limit": 200})
        if r.status_code != 200:
            raise BrokerError(f"orders failed (HTTP {r.status_code})")
        return r.json()

    def reconcile(self, local_positions: list) -> dict:
        """Compare broker positions/cash with the local ledger; report discrepancies (never auto-correct)."""
        acct = self.verify_account()
        broker = {p["symbol"]: float(p["qty"]) for p in self.positions()}
        local = {p["symbol"]: float(p["qty"]) for p in local_positions}
        diffs = [{"symbol": s, "broker_qty": broker.get(s, 0), "local_qty": local.get(s, 0)} for s in sorted(set(broker) | set(local)) if abs(broker.get(s, 0) - local.get(s, 0)) > 1e-9]
        unknown = store.q("SELECT client_order_id FROM orders WHERE status IN ('UNKNOWN','PENDING_SUBMIT')")
        return {"ok": not diffs and not unknown, "position_differences": diffs, "unknown_orders": [u["client_order_id"] for u in unknown],
                "broker_equity": acct["equity"], "broker_cash": acct["cash"]}


class MockBroker:
    """Deterministic in-memory broker for automated tests (same interface). Can script failures."""

    def __init__(self, fail_mode: Optional[str] = None, equity=100_000.0):
        self.fail_mode, self.orders, self._pos, self.equity = fail_mode, {}, {}, equity
        self.submit_calls = 0

    def verify_account(self):
        return {"paper_endpoint": True, "status": "ACTIVE", "account_suffix": "TEST", "trading_blocked": False,
                "equity": self.equity, "cash": self.equity, "buying_power": self.equity, "currency": "USD", "ok": True}

    def submit_buy(self, symbol, qty, coid, kind, take_profit=None, stop_loss=None):
        existing = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))
        if existing:
            return {**existing[0], "duplicate_prevented": True}
        store.ex("INSERT INTO orders(client_order_id,symbol,side,qty,kind,status,submitted_at,updated_at,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                 (coid, symbol, "buy", qty, kind, "PENDING_SUBMIT", store.now(), store.now(), "recorded before sending"))
        self.submit_calls += 1
        if self.fail_mode == "timeout":
            store.ex("UPDATE orders SET status='UNKNOWN', detail='timeout; NOT retried' WHERE client_order_id=?", (coid,))
            raise UnknownOrderState("unknown")
        if self.fail_mode == "reject":
            store.ex("UPDATE orders SET status='REJECTED' WHERE client_order_id=?", (coid,))
            return {"client_order_id": coid, "status": "REJECTED"}
        filled = qty // 2 if self.fail_mode == "partial" else qty
        status = "partially_filled" if self.fail_mode == "partial" else "filled"
        store.ex("UPDATE orders SET broker_order_id=?, status=?, filled_qty=?, filled_avg_price=100.0 WHERE client_order_id=?", (f"mock-{coid}", status, filled, coid))
        self._pos[symbol] = self._pos.get(symbol, 0) + filled
        return {"client_order_id": coid, "broker_order_id": f"mock-{coid}", "status": status, "filled_qty": filled}

    def submit_sell(self, symbol, qty, coid, kind):
        existing = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))
        if existing:
            return {**existing[0], "duplicate_prevented": True}
        store.ex("INSERT INTO orders(client_order_id,symbol,side,qty,kind,status,submitted_at,updated_at,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                 (coid, symbol, "sell", qty, kind, "PENDING_SUBMIT", store.now(), store.now(), "recorded before sending"))
        self.submit_calls += 1
        if self.fail_mode == "sell_reject":
            store.ex("UPDATE orders SET status='REJECTED' WHERE client_order_id=?", (coid,))
            return {"client_order_id": coid, "status": "REJECTED"}
        px = getattr(self, "sell_price", 101.0)
        store.ex("UPDATE orders SET broker_order_id=?, status='filled', filled_qty=?, filled_avg_price=?, detail=? WHERE client_order_id=?",
                 (f"mock-{coid}", qty, px, json.dumps({"filled_at": store.now()}), coid))
        self._pos[symbol] = max(0, self._pos.get(symbol, 0) - qty)
        return {"client_order_id": coid, "broker_order_id": f"mock-{coid}", "status": "filled", "filled_qty": qty, "filled_avg_price": px, "filled_at": store.now()}

    def refresh_order(self, coid):
        """Partial fills complete on refresh (the scripted 'partial' mode fills the rest later)."""
        r = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))
        if not r:
            return {"client_order_id": coid, "status": "NOT_FOUND_AT_BROKER"}
        o = r[0]
        if o["status"] == "partially_filled" and self.fail_mode == "partial":
            store.ex("UPDATE orders SET status='filled', filled_qty=qty, detail=? WHERE client_order_id=?", (json.dumps({"filled_at": store.now()}), coid))
            self._pos[o["symbol"]] = o["qty"]
            o = store.q("SELECT * FROM orders WHERE client_order_id=?", (coid,))[0]
        d = {}
        try:
            d = json.loads(o["detail"] or "{}")
        except Exception:
            pass
        return {"client_order_id": coid, "broker_order_id": o["broker_order_id"], "status": o["status"], "filled_qty": o["filled_qty"], "filled_avg_price": o["filled_avg_price"], "filled_at": d.get("filled_at")}

    def positions(self):
        return [{"symbol": s, "qty": str(q)} for s, q in self._pos.items()]

    def reconcile(self, local_positions):
        broker = dict(self._pos)
        local = {p["symbol"]: float(p["qty"]) for p in local_positions}
        diffs = [{"symbol": s, "broker_qty": broker.get(s, 0), "local_qty": local.get(s, 0)} for s in sorted(set(broker) | set(local)) if abs(broker.get(s, 0) - local.get(s, 0)) > 1e-9]
        unknown = store.q("SELECT client_order_id FROM orders WHERE status IN ('UNKNOWN','PENDING_SUBMIT')")
        return {"ok": not diffs and not unknown, "position_differences": diffs, "unknown_orders": [u["client_order_id"] for u in unknown]}

    def close_position(self, symbol):
        self._pos.pop(symbol, None); return True
