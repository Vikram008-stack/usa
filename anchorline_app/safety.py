"""Deterministic safety engine. Pure functions, no I/O, no LLM: every order must pass here before any broker call.

An attractive score can never override a violation returned by check_order().
"""
from dataclasses import dataclass, field
from typing import Optional

from .brain import SAFETY_LOCKED

MAX_DATA_AGE_S = 120.0


@dataclass
class Portfolio:
    equity: float
    cash: float
    start_equity: float = SAFETY_LOCKED["starting_capital"]
    day_start_equity: Optional[float] = None
    positions: list = field(default_factory=list)       # dicts: symbol, sector, value, stop_pct
    pending: list = field(default_factory=list)         # open/pending orders, same shape (value = notional)
    kill_switch: bool = False
    state_verified: bool = True                          # broker/local reconciliation succeeded


@dataclass
class Proposal:
    symbol: str
    sector: str
    price: float
    notional: float
    stop_pct: float
    adv_usd: Optional[float]
    spread_pct: Optional[float]
    data_age_s: Optional[float]
    halted: bool = False
    engineering_cap_usd: Optional[float] = None


def stop_cost(stop_pct: float, spread_pct: float) -> float:
    return stop_pct + 2 * (spread_pct or 0.0)


def size_position(tier_pct: float, p: Portfolio, prop: Proposal, adv_usd, safety=SAFETY_LOCKED, engineering_cap=None) -> dict:
    """Actual size = min(allocation ceiling, cash, stock capacity, sector capacity, risk budget, liquidity, aggregate risk).
    Returns EVERY term so the UI can display the calculation."""
    exposure = lambda items, key, val: sum(i["value"] for i in items if i.get(key) == val)
    held = exposure(p.positions, "symbol", prop.symbol) + exposure(p.pending, "symbol", prop.symbol)
    sector_used = exposure(p.positions, "sector", prop.sector) + exposure(p.pending, "sector", prop.sector)
    pending_cash = sum(i["value"] for i in p.pending)
    agg_risk = sum(i["value"] * i.get("stop_pct", 0.02) for i in p.positions + p.pending)
    sc = max(stop_cost(prop.stop_pct, prop.spread_pct or 0.0), 1e-6)
    limits = {
        "allocation_ceiling": tier_pct * p.equity,
        "available_cash": p.cash - pending_cash,
        "remaining_stock_exposure": safety["max_single_stock_pct"] * p.equity - held,
        "remaining_sector_exposure": safety["max_sector_pct"] * p.equity - sector_used,
        "risk_budget": safety["risk_per_trade_pct"] * p.equity / sc,
        "liquidity_1pct_adv": 0.01 * adv_usd if adv_usd else 0.0,
        "aggregate_open_risk_room": (safety["max_aggregate_open_risk_pct"] * p.equity - agg_risk) / max(prop.stop_pct, 1e-6),
    }
    if engineering_cap is not None:
        limits["engineering_test_cap"] = engineering_cap
    binding = min(limits, key=limits.get)
    size = max(0.0, limits[binding])
    shares = int(size // prop.price) if prop.price > 0 else 0
    return {"limits": limits, "binding": binding, "size_usd": size, "shares": shares,
            "final_notional": shares * prop.price,
            "formula": "min(" + ", ".join(limits) + ");  risk_budget = risk_per_trade x equity / (stop% + 2 x spread%)"}


def check_order(p: Portfolio, prop: Proposal, safety=SAFETY_LOCKED) -> list:
    """Returns list of violation strings; empty list means the safety engine allows the order."""
    v = []
    if p.kill_switch:
        v.append("KILL_SWITCH active")
    if not p.state_verified:
        v.append("portfolio state cannot be verified")
    if p.equity <= 0 or p.equity != p.equity:
        v.append("invalid equity")
        return v
    if prop.halted:
        v.append("stock halted")
    if prop.price is None or prop.price < safety["min_price_usd"]:
        v.append(f"price below ${safety['min_price_usd']:.0f}")
    if prop.adv_usd is None or prop.adv_usd < safety["min_adv_usd"]:
        v.append("average daily dollar volume below $10M or unavailable")
    if prop.spread_pct is None:
        v.append("bid-ask spread unavailable")
    elif prop.spread_pct > safety["max_spread_pct"]:
        v.append("bid-ask spread above 0.5%")
    if prop.data_age_s is None or prop.data_age_s > MAX_DATA_AGE_S:
        v.append("market data stale or missing")
    if prop.notional <= 0:
        v.append("non-positive order size")
    sym_exposure = sum(i["value"] for i in p.positions + p.pending if i["symbol"] == prop.symbol)
    if sym_exposure > 0:
        v.append("duplicate: position or pending order already exists for symbol")
    if len(p.positions) + len(p.pending) >= safety["max_positions"]:
        v.append("maximum simultaneous positions reached (incl. pending orders)")
    pending_cash = sum(i["value"] for i in p.pending)
    if prop.notional > p.cash - pending_cash + 1e-9:
        v.append("insufficient cash (after pending orders)")
    if sym_exposure + prop.notional > safety["max_single_stock_pct"] * p.equity + 1e-9:
        v.append("single-stock allocation limit breached")
    sector_exp = sum(i["value"] for i in p.positions + p.pending if i["sector"] == prop.sector) + prop.notional
    if sector_exp > safety["max_sector_pct"] * p.equity + 1e-9:
        v.append("sector allocation limit breached")
    if prop.notional * stop_cost(prop.stop_pct, prop.spread_pct or 0) > safety["risk_per_trade_pct"] * p.equity * 1.000001:
        v.append("planned risk per trade above 0.2% of equity")
    agg = sum(i["value"] * i.get("stop_pct", 0.02) for i in p.positions + p.pending) + prop.notional * prop.stop_pct
    if agg > safety["max_aggregate_open_risk_pct"] * p.equity * 1.000001:
        v.append("aggregate planned open risk above 1% of equity")
    if p.day_start_equity and p.equity <= p.day_start_equity * (1 - safety["max_daily_loss_pct"]):
        v.append("maximum daily portfolio loss reached")
    if p.equity <= p.start_equity * (1 - safety["max_pilot_drawdown_pct"]):
        v.append("maximum pilot drawdown reached (kill switch condition)")
    if prop.engineering_cap_usd is not None and prop.notional > prop.engineering_cap_usd + 1e-9:
        v.append("engineering-test cap exceeded")
    return v


def should_trip_kill_switch(p: Portfolio, safety=SAFETY_LOCKED) -> Optional[str]:
    if p.equity <= p.start_equity * (1 - safety["max_pilot_drawdown_pct"]):
        return "pilot drawdown limit breached"
    if p.day_start_equity and p.equity <= p.day_start_equity * (1 - safety["max_daily_loss_pct"]):
        return "daily loss limit breached"
    if not p.state_verified:
        return "portfolio state unverifiable"
    return None
