"""Rejected-opportunity tracker (research only, no orders).

For every rejected event: first realistically executable price (first regular-session minute bar at/after decision time + latency, entry at that bar's
open plus modelled half-spread), then track 3 trading days: returns at +15m, +1h, close, day1/2/3, MFE/MAE, which fixed exit rule (target/stop pairs)
would have hit first, net hypothetical return after costs, rejection reason, data completeness and rubric version.

Classification never uses 'price rose' alone: an opportunity is 'MISSED' only if the best fixed exit rule hits its target before its stop AND the net
return after costs is > 0; 'LOSS_AVOIDED' if the stop would have been hit first or the net return was negative; otherwise 'NEUTRAL';
'INCOMPLETE' if the 3-day window is not fully observed.
"""
import numpy as np
import pandas as pd

from anchorline import data, sim

RULES = {"T2_S1": (.02, .01), "T3_S15": (.03, .015), "T5_S2": (.05, .02)}   # (target, stop)
HORIZ_MIN = {"ret_15m": 15, "ret_1h": 60}


def track_one(symbol, t_event, adv_usd, minute, rubric="V1", reason="", cost_mult=1.0):
    m = minute.get(symbol)
    base = {"symbol": symbol, "event_time": t_event, "rejection_reason": reason, "rubric_version": rubric}
    if m is None:
        return {**base, "status": "INCOMPLETE", "completeness": 0.0, "note": "no minute data"}
    t_ns = pd.Timestamp(t_event).value
    j = int(np.searchsorted(m["t"], t_ns + int(sim.LATENCY_S * 1e9), side="left"))
    while j < len(m["t"]) and not (570 <= m["mod"][j] < 960):
        j += 1
    if j >= len(m["t"]):
        return {**base, "status": "INCOMPLETE", "completeness": 0.0, "note": "no executable bar after event"}
    cost = 2 * sim.half_spread_bps(adv_usd) / 1e4 * cost_mult if np.isfinite(adv_usd) else .002
    entry = float(m["o"][j]) * (1 + cost / 4)
    sess = m["sess"]
    days = np.unique(sess[j:])[:3]
    end = int(np.searchsorted(sess, days[-1], side="right")) if len(days) else j
    o, h, l, c, mod, t = (m[k][j:end] for k in ("o", "h", "l", "c", "mod", "t"))
    rth = (mod >= 570) & (mod < 960)
    o, h, l, c, t, s = o[rth], h[rth], l[rth], c[rth], t[rth], sess[j:end][rth]
    out = {**base, "entry_time": pd.Timestamp(t[0], tz="UTC") if len(t) else pd.NaT, "entry_price": entry, "sessions_observed": int(len(days)),
           "completeness": min(1.0, len(days) / 3)}
    for k, mins in HORIZ_MIN.items():
        i = int(np.searchsorted(t, t[0] + mins * 60 * 10 ** 9, side="right")) - 1
        out[k] = float(c[i] / entry - 1 - cost) if len(t) and i < len(c) and t[i] - t[0] <= (mins + 5) * 60 * 10 ** 9 else np.nan
    for n, d in enumerate(days, 1):
        mk = s == d
        out[f"ret_day{n}_close"] = float(c[mk][-1] / entry - 1 - cost) if mk.any() else np.nan
    out["ret_close_day1"] = out.get("ret_day1_close", np.nan)
    out["mfe"] = float(h.max() / entry - 1) if len(h) else np.nan
    out["mae"] = float(l.min() / entry - 1) if len(l) else np.nan
    best, best_net = None, -9
    for name, (tp, sl) in RULES.items():
        hit, net = "time", float(c[-1] / entry - 1 - cost) if len(c) else np.nan
        for i in range(len(h)):
            up, dn = h[i] >= entry * (1 + tp), l[i] <= entry * (1 - sl)
            if dn and up:
                hit, net = "stop_first_ambiguous", -sl - cost; break   # same bar: conservative
            if dn:
                hit, net = "stop", -sl - cost; break
            if up:
                hit, net = "target", tp - cost; break
        out[f"{name}_first_hit"], out[f"{name}_net"] = hit, net
        if np.isfinite(net) and net > best_net:
            best, best_net = name, net
    out["best_rule"], out["best_net_return"] = best, best_net if best else np.nan
    out["cost_pct"] = cost
    if out["completeness"] < 1:
        out["status"] = "INCOMPLETE"
    elif out[f"{best}_first_hit"] == "target" and best_net > 0:
        out["status"] = "MISSED"
    elif best_net <= 0 or out[f"{best}_first_hit"].startswith("stop"):
        out["status"] = "LOSS_AVOIDED"
    else:
        out["status"] = "NEUTRAL"
    return out


def track_many(df, rubric="V1", reason_col="reason", limit=None):
    """df needs symbol, event_time_utc, adv_usd, <reason_col>."""
    minute = data.minute_by_symbol()
    rows = [track_one(r.symbol, r.event_time_utc, r.adv_usd, minute, rubric, getattr(r, reason_col, "")) | {"event_id": r.event_id}
            for r in (df.head(limit) if limit else df).itertuples()]
    return pd.DataFrame(rows)


def dashboard(t: pd.DataFrame) -> dict:
    done = t[t.status != "INCOMPLETE"]
    g = done.groupby("status").best_net_return.agg(["count", "mean", "sum"])
    by_reason = done.assign(reason=done.rejection_reason.str.replace(r"[\d\.]+", "#", regex=True).str[:60]).groupby("reason").apply(
        lambda x: pd.Series({"n": len(x), "missed": int((x.status == "MISSED").sum()), "loss_avoided": int((x.status == "LOSS_AVOIDED").sum()),
                             "mean_best_net": x.best_net_return.mean()}), include_groups=False).sort_values("n", ascending=False)
    return {"tracked": int(len(t)), "complete": int(len(done)), "incomplete": int(len(t) - len(done)), "by_status": g.round(4).to_dict("index"),
            "by_reason": by_reason.round(4).to_dict("index")}
