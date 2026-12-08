"""Orchestration: candidates -> features -> simulated outcomes -> stage scores/decisions -> portfolio.

Run:  python -m anchorline.pipeline prep      (features + simulation matrix; slow, cached)
"""
import sys
import time

import numpy as np
import pandas as pd

from . import data, engine, features as F, sim
from .common import OUT, log_provenance

ENTRIES_NEWS = sim.ENTRY_MODES
ENTRIES_DAILY = ["first", "next_open"]


def candidates() -> tuple:
    ev = pd.read_parquet(OUT / "_events.parquet")
    ev["et_day"] = ev.event_time_utc.dt.tz_convert(data.ET).dt.date
    ok = ev[(ev.mandatory_rejection == "") & ev.event_category.isin(list("ABCD")) & (ev.news_score >= 50)].copy()
    rejected = ev[~ev.event_id.isin(ok.event_id)].copy()
    rejected["reject_reason"] = np.where(rejected.mandatory_rejection != "", rejected.mandatory_rejection,
                                         np.where(~rejected.event_category.isin(list("ABCD")), "category outside A-D (long-only; macro not company-specific)",
                                                  "news score below 50"))
    ok = ok.sort_values("event_time_utc")
    # contradictory news -> mandatory rejection for buys
    contra = ok[ok.contradictory_news_24h]
    rejected = pd.concat([rejected, contra.assign(reject_reason="contradictory material news within 24h")])
    ok = ok[~ok.contradictory_news_24h]
    # one event per symbol per ET day (avoid duplicate orders): keep the earliest, highest score
    ok = ok.sort_values(["symbol", "et_day", "news_score"], ascending=[True, True, False]).drop_duplicates(["symbol", "et_day"])
    ok = ok.sort_values("event_time_utc").reset_index(drop=True)
    return ok, rejected


def attach_features(c: pd.DataFrame) -> pd.DataFrame:
    rows = []
    t0 = time.time()
    for i, r in enumerate(c.itertuples()):
        d = r.event_time_utc.tz_convert(data.ET).tz_localize(None)
        asof = d.normalize()
        cq = F.company_quality(r.symbol, asof, r.sector, r.sector_etf)
        rc = F.risk_components(r.symbol, asof, cq, r.neg_news_5d)
        m = F.market_state(asof)
        rows.append({**cq, **rc, "spy_ret20": m["spy_ret20"], "spy_dd60": m["spy_dd60"]})
        if i % 500 == 0:
            print(f"  features {i}/{len(c)} ({time.time()-t0:.0f}s)", flush=True)
    f = pd.DataFrame(rows)
    out = pd.concat([c.reset_index(drop=True), f], axis=1)
    out["score_sig"] = out["news_score"]  # financial significance proxy for impact rubric (earnings overridden below)
    return out


def regime(row) -> str:
    v = row["vix"]
    vol = "calm" if v < 20 else "elevated" if v < 30 else "stress"
    trend = "up" if row["spy_ret20"] > 0 else "down"
    return f"{vol}-vol/{trend}"


def run_sims(c: pd.DataFrame, exits=None) -> pd.DataFrame:
    exits = exits or list(sim.ALL_EXITS)
    out = []
    t0 = time.time()
    for i, r in enumerate(c.itertuples()):
        modes = ENTRIES_NEWS if r.source == "news" else ENTRIES_DAILY
        for mode in modes:
            for xn in exits:
                res = sim.simulate(r.symbol, r.event_time_utc, mode, sim.ALL_EXITS[xn], r.atr_pct if np.isfinite(r.atr_pct) else .02,
                                   r.adv_usd)
                if res is None:
                    continue
                res["event_id"] = r.event_id
                out.append(res)
        if i % 250 == 0:
            print(f"  sims {i}/{len(c)} rows={len(out)} ({time.time()-t0:.0f}s)", flush=True)
    return pd.DataFrame(out)


def prep() -> None:
    cands, rej = candidates()
    print("candidates:", len(cands), cands.groupby("source").size().to_dict())
    pos = cands.copy()   # all sentiments are simulated (research mode) so rubric/sentiment validity can be tested
    feats = attach_features(pos)
    feats.to_parquet(OUT / "_cands_features.parquet", index=False)
    rej.to_parquet(OUT / "_rejected_events.parquet", index=False)
    # simulate everything (long entries) for all sentiments with the full matrix only for positives; others: base config
    pos_mask = feats.sentiment == "positive"
    m_pos = run_sims(feats[pos_mask])
    base = run_sims(feats[~pos_mask], exits=["C", "TIME3"])
    base = base[base.entry_mode.isin(["first", "next_open"])]
    mat = pd.concat([m_pos.assign(research_only=False), base.assign(research_only=True)], ignore_index=True)
    mat.to_parquet(OUT / "_sim_matrix.parquet", index=False)
    print("sim rows:", len(mat))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "prep":
        prep()
