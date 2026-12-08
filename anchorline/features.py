"""Stages 2-3 features: point-in-time company quality (sector-percentile) and risk measurements.

Everything is evaluated AS OF the last close strictly before the event date, and fundamentals only
use facts whose SEC `filed` date is <= the event date (point-in-time).
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from . import data
from .common import OUT, log_provenance

FIN_SECTORS = {"Financial Services", "Real Estate"}
W_QUALITY = {"growth_rev": .15, "growth_eps": .15, "profit": .15, "cashflow": .15, "debt": .15, "valuation": .10, "sector": .15}


# ------------------------------------------------------------------ price-based risk features
@lru_cache(maxsize=1)
def price_features() -> dict:
    out = {}
    spy = data.daily_by_symbol()["SPY"]
    spy_ret = pd.Series(spy["c"], index=spy["date"]).pct_change()
    for s, d in data.daily_by_symbol().items():
        c = pd.Series(d["c"], index=d["date"]); h = pd.Series(d["h"], index=d["date"]); l = pd.Series(d["l"], index=d["date"])
        prev = c.shift(1)
        tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
        ret = c.pct_change()
        gap = (pd.Series(d["o"], index=d["date"]) / prev - 1)
        beta = ret.rolling(60).cov(spy_ret) / spy_ret.rolling(60).var()
        out[s] = pd.DataFrame({
            "atr_pct": (tr.rolling(14).mean() / c), "vol20": ret.rolling(20).std() * np.sqrt(252),
            "adv_usd": (pd.Series(d["craw"], index=d["date"]) * pd.Series(d["v"], index=d["date"])).rolling(20).mean(),
            "price": pd.Series(d["craw"], index=d["date"]), "beta60": beta,
            "gap_freq60": (gap.abs() > .02).rolling(60).mean(),
            "ret5": c.pct_change(5), "ret20": c.pct_change(20), "ret60": c.pct_change(60), "ret120": c.pct_change(120),
            "dd60": c / c.rolling(60).max() - 1,
        })
    return out


@lru_cache(maxsize=None)
def _pf(symbol: str, dkey: str) -> pd.Series:
    df = price_features()[symbol]
    i = int(np.searchsorted(df.index.values, np.datetime64(dkey), side="left")) - 1
    return df.iloc[i] if i >= 0 else pd.Series(dtype=float)


def pf(symbol: str, date) -> pd.Series:
    """Price features as of the last close before `date`."""
    return _pf(symbol, str(pd.Timestamp(date).normalize().date()))


def market_state(date) -> dict:
    spy = pf("SPY", date)
    md = data.macro_daily()
    v = md["VIXCLS"].dropna()
    i = int(np.searchsorted(v.index.values, np.datetime64(pd.Timestamp(date).normalize()), side="left")) - 1
    return {"vix": float(v.iloc[i]) if i >= 0 else np.nan, "spy_ret5": spy.get("ret5", np.nan),
            "spy_ret20": spy.get("ret20", np.nan), "spy_dd60": spy.get("dd60", np.nan)}


def sector_etf_ret(sector_etf: str, date, col="ret20") -> float:
    return float(pf(sector_etf, date).get(col, np.nan))


# ------------------------------------------------------------------ fundamentals (point-in-time)
@lru_cache(maxsize=1)
def _facts() -> pd.DataFrame:
    f = pd.read_parquet(OUT / "06_company_fundamentals.parquet")
    f = f[f.unit.isin(["USD", "USD/shares", "shares"])].copy()
    f["pe"] = pd.to_datetime(f["period_end"]); f["ps"] = pd.to_datetime(f["period_start"]); f["fd"] = pd.to_datetime(f["filed"])
    f["dur"] = (f["pe"] - f["ps"]).dt.days
    return f


class _Fact:
    __slots__ = ("value", "dur", "pe")

    def __init__(self, value, dur, pe):
        self.value, self.dur, self.pe = value, dur, pe


class _SymFacts:
    """Per-symbol numpy index: metric -> arrays (period_end days, filed days, duration days, value)."""

    def __init__(self, sym: str):
        f = _facts()
        f = f[f.symbol == sym]
        self.n = len(f)
        self.fd_all = f["fd"].values.astype("datetime64[D]").astype("int64")
        self.by = {}
        for metric, g in f.groupby("metric"):
            g = g.sort_values(["pe", "fd"])
            self.by[metric] = (g["pe"].values.astype("datetime64[D]").astype("int64"),
                               g["fd"].values.astype("datetime64[D]").astype("int64"),
                               g["dur"].values.astype("float64"), g["value"].values.astype("float64"))


@lru_cache(maxsize=None)
def _sym_facts(sym: str) -> _SymFacts:
    return _SymFacts(sym)


def _kind_mask(dur, kind):
    if kind == "annual":
        return (dur > 330) & (dur < 380)
    if kind == "quarter":
        return (dur > 70) & (dur < 110)
    if kind == "instant":
        return np.isnan(dur)
    return np.ones(len(dur), bool)


def _latest(sf: _SymFacts, metric: str, asof: pd.Timestamp, dur=None):
    a = sf.by.get(metric)
    if a is None:
        return None
    pe, fd, du, val = a
    mask = (fd <= asof.to_datetime64().astype("datetime64[D]").astype("int64")) & _kind_mask(du, dur)
    idx = np.nonzero(mask)[0]
    if not len(idx):
        return None
    j = idx[-1]  # arrays are sorted by (period_end, filed): the last masked row is newest period, latest filing
    return _Fact(val[j], du[j], pe[j])


def _yoy(sf, metric, asof, dur):
    cur = _latest(sf, metric, asof, dur)
    if cur is None:
        return np.nan
    pe, fd, du, val = sf.by[metric]
    a = asof.to_datetime64().astype("datetime64[D]").astype("int64")
    mask = (fd <= a) & (np.abs(du - cur.dur) <= 12) & ((pe - cur.pe) >= -380) & ((pe - cur.pe) <= -350)
    idx = np.nonzero(mask)[0]
    if not len(idx):
        return np.nan
    p = val[idx[-1]]
    if p == 0 or np.isnan(p):
        return np.nan
    return (cur.value - p) / abs(p)


def company_metrics(sym: str, asof, sector: str) -> dict:
    return _company_metrics(sym, str(pd.Timestamp(asof).normalize().date()), sector)


@lru_cache(maxsize=None)
def _company_metrics(sym: str, asof_key: str, sector: str) -> dict:
    asof = pd.Timestamp(asof_key)
    df = _sym_facts(sym)
    m = {}
    rq, ra = _yoy(df, "Revenue", asof, "quarter"), _yoy(df, "Revenue", asof, "annual")
    eq, ea = _yoy(df, "EPS_Diluted", asof, "quarter"), _yoy(df, "EPS_Diluted", asof, "annual")
    m["rev_yoy"] = rq if np.isfinite(rq) else ra
    m["eps_yoy"] = eq if np.isfinite(eq) else ea
    rev = _latest(df, "Revenue", asof, "annual")
    oi, ni = _latest(df, "OperatingIncome", asof, "annual"), _latest(df, "NetIncome", asof, "annual")
    ocf, cap = _latest(df, "OperatingCashFlow", asof, "annual"), _latest(df, "Capex", asof, "annual")
    eqty, ast = _latest(df, "Equity", asof), _latest(df, "Assets", asof)
    debt, liab = _latest(df, "LongTermDebt", asof), _latest(df, "Liabilities", asof)
    eps_ann = _latest(df, "EPS_Diluted", asof, "annual")
    R = rev.value if rev is not None else np.nan
    fin = sector in FIN_SECTORS
    if fin:  # banks/insurers/REITs: operating margin, FCF and debt/equity are not meaningful
        m["profit"] = (ni.value / R) if (ni is not None and R and R > 0) else np.nan          # net margin
        m["cashflow"] = (ni.value / eqty.value) if (ni is not None and eqty is not None and eqty.value > 0) else np.nan  # ROE
        m["debt"] = (eqty.value / ast.value) if (eqty is not None and ast is not None and ast.value > 0) else np.nan     # equity ratio (higher better)
    else:
        m["profit"] = (oi.value / R) if (oi is not None and R and R > 0) else np.nan
        capex = cap.value if cap is not None else 0.0
        m["cashflow"] = ((ocf.value - capex) / R) if (ocf is not None and R and R > 0) else np.nan
        de = (debt.value / eqty.value) if (debt is not None and eqty is not None and eqty.value > 0) else np.nan
        m["debt"] = -de if np.isfinite(de) else np.nan            # lower leverage better -> negate for ranking
        if eqty is not None and eqty.value <= 0:
            m["debt"] = -99.0
    px = pf(sym, asof).get("price", np.nan)
    m["pe"] = (px / eps_ann.value) if (eps_ann is not None and eps_ann.value > 0) else np.nan
    m["eps_ann"] = eps_ann.value if eps_ann is not None else np.nan
    m["ocf_neg"] = bool(ocf is not None and ocf.value < 0)
    m["distressed"] = bool((eqty is not None and eqty.value <= 0) or (m["ocf_neg"] and np.isfinite(m.get("debt", np.nan)) and m["debt"] < -3))
    m["n_filings_known"] = int((df.fd_all <= asof.to_datetime64().astype("datetime64[D]").astype("int64")).sum())
    return m


def _pct_rank(x: float, peers: list) -> float:
    peers = [p for p in peers if np.isfinite(p)]
    if not np.isfinite(x) or len(peers) < 4:
        return np.nan
    return 100.0 * (sum(p < x for p in peers) + .5 * sum(p == x for p in peers)) / len(peers)


@lru_cache(maxsize=None)
def _sector_peer_metrics(sector: str, date_key: str) -> dict:
    u = data.universe()
    peers = u[(u.sector == sector) & (u.type == "stock")].symbol.tolist()
    return {p: company_metrics(p, date_key, sector) for p in peers}


@lru_cache(maxsize=None)
def _sector_strength(sym: str, dkey: str, sector: str, sector_etf: str):
    u = data.universe()
    etfs = u[u.type == "sector_etf"].symbol.tolist()
    se = _pct_rank(sector_etf_ret(sector_etf, dkey, "ret60"), [sector_etf_ret(e, dkey, "ret60") for e in etfs])
    peer_syms = u[(u.sector == sector) & (u.type == "stock")].symbol.tolist()
    st = _pct_rank(float(pf(sym, dkey).get("ret120", np.nan)), [float(pf(p, dkey).get("ret120", np.nan)) for p in peer_syms])
    return se, st


def company_quality(sym: str, asof, sector: str, sector_etf: str) -> dict:
    """0-100 score from sector-percentile ranks (point-in-time) using the spec weights; missing parts re-normalised."""
    key = str(pd.Timestamp(asof).to_period("M").start_time.date())   # peers refreshed monthly (cache)
    peers = _sector_peer_metrics(sector, key)
    me = company_metrics(sym, asof, sector)
    parts = {
        "growth_rev": _pct_rank(me["rev_yoy"], [p["rev_yoy"] for p in peers.values()]),
        "growth_eps": _pct_rank(me["eps_yoy"], [p["eps_yoy"] for p in peers.values()]),
        "profit": _pct_rank(me["profit"], [p["profit"] for p in peers.values()]),
        "cashflow": _pct_rank(me["cashflow"], [p["cashflow"] for p in peers.values()]),
        "debt": _pct_rank(me["debt"], [p["debt"] for p in peers.values()]),
        "valuation": (100 - _pct_rank(me["pe"], [p["pe"] for p in peers.values()])) if np.isfinite(me["pe"]) else
                     (0.0 if np.isfinite(me["eps_ann"]) else np.nan),   # negative EPS -> worst valuation score
    }
    # sector & competitive strength: sector ETF vs all sector ETFs (60d) + stock vs sector peers (120d)
    se, st = _sector_strength(sym, str(pd.Timestamp(asof).normalize().date()), sector, sector_etf)
    parts["sector"] = np.nanmean([se, st]) if (np.isfinite(se) or np.isfinite(st)) else np.nan
    avail = {k: v for k, v in parts.items() if np.isfinite(v)}
    wsum = sum(W_QUALITY[k] for k in avail)
    score = sum(W_QUALITY[k] * v for k, v in avail.items()) / wsum if wsum >= .5 else np.nan
    if me["distressed"] and np.isfinite(score):
        score = min(score, 55.0)            # distressed companies cannot rank Medium/High
    return {"company_score": score, "components_available": len(avail), "distressed": me["distressed"],
            "ocf_negative": me["ocf_neg"], "debt_metric": me["debt"], **{f"cq_{k}": v for k, v in parts.items()}}


# ------------------------------------------------------------------ risk score (Stage 3.2)
def _lin(x, lo, hi):
    if not np.isfinite(x):
        return 50.0
    return float(np.clip((x - lo) / (hi - lo), 0, 1) * 100)


def risk_components(sym: str, date, cq: dict, neg_news_5d: int) -> dict:
    p = pf(sym, date); m = market_state(date)
    vol = _lin(p.get("atr_pct", np.nan), .01, .05)
    adv = p.get("adv_usd", np.nan)
    liq = 100.0 if not np.isfinite(adv) else float(np.clip((np.log10(5e8) - np.log10(max(adv, 1))) / (np.log10(5e8) - np.log10(1e7)), 0, 1) * 100)
    comp = 0.0
    comp += 60 if cq.get("distressed") else 0
    comp += 20 if cq.get("ocf_negative") else 0
    comp += min(40, 20 * neg_news_5d)
    comp = min(comp, 100.0)
    mkt = np.nanmean([_lin(m["vix"], 15, 35), _lin(-m["spy_ret5"], .0, .04) if np.isfinite(m["spy_ret5"]) else 50,
                      _lin(-m["spy_dd60"], .02, .10) if np.isfinite(m["spy_dd60"]) else 50])
    return {"risk_volatility": vol, "risk_liquidity": liq, "risk_company": comp, "risk_market": float(mkt),
            "atr_pct": p.get("atr_pct", np.nan), "adv_usd": adv, "price": p.get("price", np.nan),
            "beta60": p.get("beta60", np.nan), "gap_freq60": p.get("gap_freq60", np.nan), "vix": m["vix"],
            "spy_ret5": m["spy_ret5"]}


W_RISK = {"volatility": .20, "liquidity": .15, "company": .20, "market": .15, "portfolio": .20, "execution": .10}


def risk_score(rc: dict, portfolio_risk: float = 0.0, execution_risk: float = 10.0) -> float:
    return (W_RISK["volatility"] * rc["risk_volatility"] + W_RISK["liquidity"] * rc["risk_liquidity"]
            + W_RISK["company"] * rc["risk_company"] + W_RISK["market"] * rc["risk_market"]
            + W_RISK["portfolio"] * portfolio_risk + W_RISK["execution"] * execution_risk)
