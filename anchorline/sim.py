"""Trade simulator: entry timing + exit strategies on minute bars (preferred) or daily bars.

Conservative conventions (documented in the methodology report):
  * Entry price = OPEN of the first executable regular-session bar at/after the decision time, plus half-spread slippage.
  * If stop and target are both touched inside one bar, the STOP is assumed to fill first (ambiguity flagged).
  * Gaps: a stop gaps through to the bar open; a limit target fills at the better of target/open.
  * Max holding = close of the 3rd trading day (entry day = day 1).
  * Costs: commission 0 (Alpaca); half-spread tier by liquidity per side; stop/market exits pay extra slippage.
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from . import data

LATENCY_S = 5.0  # decision + submission latency assumption

ENTRY_MODES = ["first", "5m", "15m", "30m", "60m", "next_open", "stabilize"]


@dataclass(frozen=True)
class Exit:
    name: str
    tp: Optional[float] = None       # fractional, e.g. 0.02
    sl: Optional[float] = None
    trail: Optional[float] = None    # trailing stop distance (fraction), anchored on highs of prior bars
    partial_tp: Optional[float] = None
    partial_frac: float = 0.5
    atr_k_sl: Optional[float] = None  # stop = k*ATR%
    atr_k_tp: Optional[float] = None
    max_days: int = 3


FIXED = {k: Exit(k, tp, sl) for k, (tp, sl) in {
    "A": (.01, .005), "B": (.015, .01), "C": (.02, .01), "D": (.02, .015), "E": (.03, .02), "F": (.04, .02)}.items()}
EXTRA = {
    "ATR": Exit("ATR", atr_k_tp=2.0, atr_k_sl=1.0),
    "TRAIL": Exit("TRAIL", sl=.02, trail=.015),
    "PARTIAL": Exit("PARTIAL", sl=.015, partial_tp=.015, trail=.015),
    "TIME3": Exit("TIME3"),
}
ALL_EXITS = {**FIXED, **EXTRA}


def half_spread_bps(adv_usd: float) -> float:
    """ASSUMED per-side cost (no historical quotes downloaded): tiered by dollar volume."""
    if not np.isfinite(adv_usd):
        return 10.0
    return 2.0 if adv_usd >= 1e9 else 3.0 if adv_usd >= 2e8 else 5.0 if adv_usd >= 5e7 else 8.0


def _next_session(sess: np.ndarray, i: int, n: int = 1):
    """Date of the session n sessions after bar i (by unique sessions)."""
    return sess[i]


def find_entry_minute(m: dict, t_ns: int, mode: str):
    """Return (bar index, mode_ok). Event time t_ns (UTC ns). Entry only in regular session."""
    t, mod, sess = m["t"], m["mod"], m["sess"]
    j = int(np.searchsorted(t, t_ns + int(LATENCY_S * 1e9), side="left"))   # first RTH bar at/after decision
    if j >= len(t):
        return None
    ref = j
    # was the decision time inside the session of bar j? (event before this bar's session open => after-hours/pre-mkt)
    in_session = (t[j] - (t_ns + int(LATENCY_S * 1e9))) < 120e9 and mod[j] > 570
    if mode == "next_open":
        # first bar of the next regular session at/after the event time, never the same session if intraday
        if in_session:
            k = j
            while k < len(t) and sess[k] == sess[j]:
                k += 1
            return k if k < len(t) else None
        return j
    if mode == "first":
        return j
    if mode == "stabilize":
        end = j + 60
        for k in range(j + 5, min(end, len(t) - 5)):
            if sess[k] != sess[j]:
                break
            w_hi, w_lo = m["h"][k - 4:k + 1].max(), m["l"][k - 4:k + 1].min()
            if (w_hi - w_lo) / m["c"][k] <= 0.0025 and m["c"][k] >= m["o"][j]:
                return k + 1 if k + 1 < len(t) else None
        return None
    delay = {"5m": 5, "15m": 15, "30m": 30, "60m": 60}[mode] * 60 * 10**9
    tgt = t[j] + delay
    k = int(np.searchsorted(t, tgt, side="left"))
    if k >= len(t) or sess[k] != sess[j]:
        return None
    return k


def _exit_levels(entry: float, ex: Exit, atr_pct: float):
    sl, tp = ex.sl, ex.tp
    if ex.atr_k_sl is not None:
        sl = max(.003, ex.atr_k_sl * atr_pct)
    if ex.atr_k_tp is not None:
        tp = max(.005, ex.atr_k_tp * atr_pct)
    return sl, tp


def run_exit(o, h, l, c, sess_ids, entry_idx, entry_px, ex: Exit, atr_pct: float, max_days: int):
    """Vectorised exit scan from entry bar. Returns dict(exit_idx, exit_px, reason, ambiguous, mfe, mae, partial)."""
    # bars through the end of the max_days-th session counting entry session as day 1
    s0 = sess_ids[entry_idx]
    last_sess_pos = np.searchsorted(sess_ids, s0 + (max_days - 1), side="right")  # session ids are ordinal ranks
    end = last_sess_pos  # exclusive
    seg = slice(entry_idx, end)
    O, H, L, C = o[seg], h[seg], l[seg], c[seg]
    n = len(C)
    sl, tp = _exit_levels(entry_px, ex, atr_pct)
    stop_px = entry_px * (1 - sl) if sl else -np.inf
    tgt_px = entry_px * (1 + tp) if tp else np.inf
    ambiguous = False
    # trailing stop (anchored on highs of PRIOR bars, so no same-bar look-ahead)
    if ex.trail:
        run_hi = np.maximum.accumulate(np.concatenate([[entry_px], H[:-1]]))
        trail_lvl = np.maximum(stop_px, run_hi * (1 - ex.trail)) if sl else run_hi * (1 - ex.trail)
        # trailing only activates after price has been at least +trail above entry
        active = run_hi >= entry_px * (1 + ex.trail)
        lvl = np.where(active, trail_lvl, stop_px)
    else:
        lvl = np.full(n, stop_px)
    part_frac, part_ret = 0.0, 0.0
    start_i = 0
    if ex.partial_tp:
        ptgt = entry_px * (1 + ex.partial_tp)
        ph = np.nonzero(H >= ptgt)[0]
        if len(ph):
            pi = ph[0]
            pre_stop = np.nonzero(L[: pi + 1] <= lvl[: pi + 1])[0]
            if not len(pre_stop):  # partial filled before any stop
                part_frac = ex.partial_frac
                fill = max(ptgt, O[pi]) if O[pi] >= ptgt else ptgt
                part_ret = fill / entry_px - 1
                # remaining half: stop moves to breakeven
                lvl = np.maximum(lvl, np.where(np.arange(n) > pi, entry_px, -np.inf))
    stop_hit = np.nonzero(L <= lvl)[0]
    tgt_hit = np.nonzero(H >= tgt_px)[0]
    si = stop_hit[0] if len(stop_hit) else n
    ti = tgt_hit[0] if len(tgt_hit) else n
    if si == n and ti == n:
        i, px, reason = n - 1, C[-1], "time"
    elif si <= ti:
        i = si
        px = O[i] if O[i] <= lvl[i] else lvl[i]    # gap through stop -> fill at open
        reason = "stop_gap" if O[i] < lvl[i] else ("trail" if (ex.trail and lvl[i] > stop_px) else "stop")
        ambiguous = (si == ti)
    else:
        i = ti
        px = max(O[i], tgt_px)
        reason = "target"
    seg_h, seg_l = H[: i + 1], L[: i + 1]
    mfe = seg_h.max() / entry_px - 1
    mae = seg_l.min() / entry_px - 1
    rem_ret = px / entry_px - 1
    gross = part_frac * part_ret + (1 - part_frac) * rem_ret
    return {"exit_idx": entry_idx + i, "exit_px": px, "reason": reason, "ambiguous": ambiguous,
            "mfe": mfe, "mae": mae, "gross_ret": gross, "partial": part_frac > 0,
            "stop_pct": sl, "target_pct": tp}


def _sess_rank(sess: np.ndarray) -> np.ndarray:
    u, inv = np.unique(sess, return_inverse=True)
    return inv


def simulate(symbol: str, t_event, entry_mode: str, ex: Exit, atr_pct: float, adv_usd: float,
             allow_daily: bool = True) -> Optional[dict]:
    """Simulate one long trade. t_event: pandas Timestamp (UTC). Returns None if no executable entry."""
    t_event = pd.Timestamp(t_event)
    if t_event.tzinfo is None:
        t_event = t_event.tz_localize("UTC")
    hs = half_spread_bps(adv_usd) / 1e4
    m = data.minute_by_symbol().get(symbol)
    use_minute = m is not None and t_event >= pd.Timestamp("2026-04-02", tz="UTC") and len(m["t"]) > 0 \
        and t_event.value + 3 * 86400e9 < m["t"][-1]
    if use_minute:
        if "rank" not in m:
            m["rank"] = _sess_rank(m["sess"])
        k = find_entry_minute(m, t_event.value, entry_mode)
        if k is None:
            return None
        entry_px = m["o"][k] * (1 + hs)
        r = run_exit(m["o"], m["h"], m["l"], m["c"], m["rank"], k, m["o"][k], ex, atr_pct, ex.max_days)
        res = {"source": "minute", "entry_time": pd.Timestamp(m["t"][k], tz="UTC"),
               "exit_time": pd.Timestamp(m["t"][r["exit_idx"]], tz="UTC")}
        base_entry = m["o"][k]
        fwd = []
        for dd in range(3):
            ii = int(np.searchsorted(m["rank"], m["rank"][k] + dd, side="right")) - 1
            fwd.append(m["c"][ii] / base_entry - 1 if m["rank"][ii] == m["rank"][k] + dd else np.nan)
    else:
        if not allow_daily or entry_mode not in ("first", "next_open"):
            return None
        d = data.daily_by_symbol().get(symbol)
        if d is None:
            return None
        et = t_event.tz_convert(data.ET)
        day = et.tz_localize(None).normalize()
        mins = et.hour * 60 + et.minute
        # pre-market (before open) -> same day's open; intraday or after close -> next session's open
        if mins < 570:
            k = int(np.searchsorted(d["date"], np.datetime64(day), side="left"))
        else:
            k = int(np.searchsorted(d["date"], np.datetime64(day), side="right"))
        if k >= len(d["date"]) - 3:
            return None
        rank = np.arange(len(d["date"]))
        r = run_exit(d["o"], d["h"], d["l"], d["c"], rank, k, d["o"][k], ex, atr_pct, ex.max_days)
        res = {"source": "daily", "entry_time": pd.Timestamp(d["date"][k], tz="UTC") + pd.Timedelta(hours=14, minutes=30),
               "exit_time": pd.Timestamp(d["date"][r["exit_idx"]], tz="UTC") + pd.Timedelta(hours=21)}
        base_entry = d["o"][k]
        fwd = [d["c"][k + dd] / base_entry - 1 for dd in range(3)]
    entry_px = base_entry * (1 + hs)
    gross = r["gross_ret"]                 # measured vs unslipped open
    # cost model: per-side half spread on entry (already in entry_px) and exit; stops/gaps pay 2x
    exit_cost = hs * (2.0 if r["reason"] in ("stop", "stop_gap", "trail") else 1.0)
    net = (1 + gross) * (1 - exit_cost) / (1 + hs) - 1
    res.update({"symbol": symbol, "entry_mode": entry_mode, "exit_strategy": ex.name,
                "entry_open": base_entry, "entry_price": entry_px,
                "gross_return": gross, "slippage_cost": (hs + exit_cost), "net_return": net,
                "exit_reason": r["reason"], "ambiguous_bar": r["ambiguous"], "mfe": r["mfe"], "mae": r["mae"],
                "stop_pct": r["stop_pct"], "target_pct": r["target_pct"], "partial": r["partial"],
                "ret_day1": fwd[0], "ret_day2": fwd[1], "ret_day3": fwd[2],
                "hold_days": max(1, int((res["exit_time"].normalize() - res["entry_time"].normalize()).days)),
                })
    return res
