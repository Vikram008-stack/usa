"""Five-stage decision engine: scoring, decision matrices, position sizing, portfolio simulation.

All numeric weights / thresholds live in CONFIG so validate.py can test alternatives.
Nothing here places orders: it only simulates on historical data.
"""
from dataclasses import dataclass, field, replace
from typing import Optional

import numpy as np
import pandas as pd

from . import features as F
from . import sim

CAPITAL = 100_000.0


@dataclass(frozen=True)
class Config:
    name: str = "spec_initial"
    news_cut: float = 50.0                 # min news score to proceed
    company_bands: tuple = (80.0, 60.0)    # High / Medium cutoffs
    event_bands: tuple = (80.0, 60.0)
    buy_cuts: tuple = (85.0, 75.0, 65.0)   # full / standard / wait
    risk_cuts: tuple = (25.0, 45.0, 60.0)
    entry_mode: str = "first"
    exit_name: str = "C"
    min_hist_n: int = 30
    use_company_gate: bool = True          # Stage 2 matrix
    use_event_gate: bool = True
    use_risk: bool = True                  # Stage 3
    use_buy_matrix: bool = True            # Stage 4 score thresholds
    max_positions: int = 10
    sector_cap: float = 0.25
    single_cap: float = 0.10
    risk_per_trade: float = 0.002
    agg_risk_cap: float = 0.01
    daily_loss_cap: float = 0.02
    drawdown_cap: float = 0.05
    tiers: tuple = (0.10, 0.075, 0.05, 0.025)


def band(x: float, cuts: tuple) -> str:
    return "High" if x >= cuts[0] else "Medium" if x >= cuts[1] else "Low"


def stage2_matrix(cq_band: str, ev_band: str) -> str:
    M = {("High", "High"): "Priority candidate", ("High", "Medium"): "Standard candidate", ("High", "Low"): "Reject",
         ("Medium", "High"): "Candidate with additional checks", ("Medium", "Medium"): "Wait", ("Medium", "Low"): "Reject",
         ("Low", "High"): "High-risk research category", ("Low", "Medium"): "Reject", ("Low", "Low"): "Reject"}
    return M[(cq_band, ev_band)]


def risk_class(score: float, cuts=(25, 45, 60)) -> str:
    return "Low" if score <= cuts[0] else "Moderate" if score <= cuts[1] else "Elevated" if score <= cuts[2] else "High"


def buy_action(buy: float, rclass: str, cuts=(85, 75, 65)) -> str:
    if rclass == "High":
        return "Reject"
    if buy >= cuts[0]:
        return "Full" if rclass == "Low" else "Reduced" if rclass == "Moderate" else "Wait"
    if buy >= cuts[1]:
        return "Standard" if rclass == "Low" else "Reduced" if rclass == "Moderate" else "Wait"
    if buy >= cuts[2]:
        return "Wait" if rclass in ("Low", "Moderate") else "Reject"
    return "Reject"


def tier_alloc(action: str, tiers=(0.10, 0.075, 0.05, 0.025)) -> float:
    return {"Full": tiers[0], "Standard": tiers[1], "Reduced": tiers[2], "Limited": tiers[3]}.get(action, 0.0)


def map_profit(e_net: float) -> float:
    if not np.isfinite(e_net):
        return np.nan
    return float(np.clip(30 + e_net * 100 * 35, 0, 100)) if e_net >= 0 else float(np.clip(30 + e_net * 100 * 30, 0, 30))


def impact_from_event(ev) -> tuple:
    """(financial impact score, surprise score, persistence score) for event-impact rubric."""
    cat = ev["event_category"]
    persist = {"A": 70, "B": 60, "D": 60, "C": 40, "E": 30}.get(cat, 30)
    if ev["source"] == "earnings_8k":
        s = abs(ev.get("eps_surprise", 0) or 0)
        imp = 100 if s >= .20 else 85 if s >= .10 else 70 if s >= .05 else 40
        return imp, imp, persist
    surprise = np.nan            # expectations unobservable for general news (flagged, weight re-normalised)
    return float(ev.get("score_sig", 50)), surprise, persist


def entry_quality(entry_open: float, prev_close: float) -> float:
    if not (np.isfinite(entry_open) and np.isfinite(prev_close) and prev_close > 0):
        return 0.0
    disp = abs(entry_open / prev_close - 1)
    return float(np.clip(100 - (disp - .01) / .04 * 100, 0, 100))


@dataclass
class Position:
    symbol: str; sector: str; size: float; entry_time: pd.Timestamp; exit_time: pd.Timestamp
    net_return: float; stop_pct: float; event_id: str


def run_portfolio(cands: pd.DataFrame, cfg: Config, rescore) -> dict:
    """cands: rows with decision outputs & simulated trade (entry_time, exit_time, net_return, stop_pct, action, symbol, sector...).
    Walks chronologically by entry_time, enforcing mandatory safety limits. Returns trades, rejections, equity curve."""
    cands = cands.sort_values("entry_time")
    cash, equity0 = CAPITAL, CAPITAL
    open_pos: list = []
    realized, trades, rejected = [], [], []
    dpnl_day, last_day = None, None
    halted = False
    peak = CAPITAL
    curve = {}
    for r in cands.itertuples():
        t = r.entry_time
        # settle positions that exited before this entry
        still = []
        for p in open_pos:
            if p.exit_time <= t:
                pnl = p.size * p.net_return
                cash += p.size + pnl
                realized.append((p.exit_time, pnl))
            else:
                still.append(p)
        open_pos = still
        equity = cash + sum(p.size for p in open_pos)     # open positions at cost (conservative: no unrealised gain)
        day = t.normalize()
        if day != last_day:
            day_start_equity, last_day = equity, day
        peak = max(peak, equity)
        why = None
        if halted or equity <= CAPITAL * (1 - cfg.drawdown_cap):
            halted, why = True, "kill switch: pilot drawdown limit"
        elif equity <= day_start_equity * (1 - cfg.daily_loss_cap):
            why = "daily portfolio loss limit"
        elif any(p.symbol == r.symbol for p in open_pos):
            why = "duplicate order / position already open"
        elif len(open_pos) >= cfg.max_positions:
            why = "max simultaneous positions"
        if why:
            rejected.append((r.event_id, r.symbol, t, why)); continue
        sector_exp = sum(p.size for p in open_pos if p.sector == r.sector)
        agg_risk = sum(p.size * p.stop_pct for p in open_pos)
        # portfolio-concentration risk component (0 until half of any limit is used, 100 at the limit)
        ratio = max(sector_exp / (cfg.sector_cap * equity), (len(open_pos) + 1) / cfg.max_positions,
                    agg_risk / (cfg.agg_risk_cap * equity))
        port_risk = float(np.clip((ratio - .5) / .5, 0, 1) * 100)
        risk, rclass, buy, action = rescore(r, port_risk)
        if action in ("Reject", "Wait"):
            rejected.append((r.event_id, r.symbol, t, f"buy matrix: {action} (buy {buy:.0f}, risk {risk:.0f} {rclass})")); continue
        stop_cost = (r.stop_pct or .02) + 2 * sim.half_spread_bps(r.adv_usd) / 1e4
        limits = {"score_tier_ceiling": tier_alloc(action, cfg.tiers) * equity,
                  "available_cash": cash,
                  "stock_exposure_capacity": cfg.single_cap * equity,
                  "sector_capacity": cfg.sector_cap * equity - sector_exp,
                  "risk_budget": cfg.risk_per_trade * equity / stop_cost,       # max $ loss / loss fraction at stop incl. costs
                  "liquidity_1pct_ADV": 0.01 * r.adv_usd if np.isfinite(r.adv_usd) else 0.0,
                  "aggregate_planned_risk": (cfg.agg_risk_cap * equity - agg_risk) / max(r.stop_pct or .02, 1e-4)}
        binding = min(limits, key=limits.get)
        size = limits[binding]
        if size < 500:   # below minimum meaningful order -> reject rather than force
            rejected.append((r.event_id, r.symbol, t, "position sizing cannot satisfy risk limits / capacity")); continue
        shares = int(size // r.entry_price)
        if shares < 1:
            rejected.append((r.event_id, r.symbol, t, "less than one share")); continue
        size = shares * r.entry_price
        cash -= size
        open_pos.append(Position(r.symbol, r.sector, size, t, r.exit_time, r.net_return, r.stop_pct or .02, r.event_id))
        trades.append({"event_id": r.event_id, "symbol": r.symbol, "sector": r.sector, "entry_time": t,
                       "exit_time": r.exit_time, "shares": shares, "position_usd": size,
                       "pct_of_equity": size / equity, "net_return": r.net_return,
                       "dollar_pnl": size * r.net_return, "action": action, "buy_score": buy, "risk_score": risk,
                       "risk_class": rclass, "sizing_binding": binding,
                       **{f"limit_{k}": v for k, v in limits.items()}})
    for p in open_pos:     # close at simulated exits (no trade left open past the pilot window)
        pnl = p.size * p.net_return
        cash += p.size + pnl
        realized.append((p.exit_time, pnl))
    tr = pd.DataFrame(trades)
    # daily equity curve from realised P&L (marked at exit); drawdown from this curve
    if realized:
        s = pd.Series({t: 0 for t, _ in realized}); s = pd.DataFrame(realized, columns=["t", "pnl"])
        s["d"] = s.t.dt.normalize()
        eq = CAPITAL + s.groupby("d").pnl.sum().sort_index().cumsum()
    else:
        eq = pd.Series(dtype=float)
    return {"trades": tr, "rejected": pd.DataFrame(rejected, columns=["event_id", "symbol", "time", "reason"]),
            "equity": eq, "halted": halted, "final_cash": cash}
