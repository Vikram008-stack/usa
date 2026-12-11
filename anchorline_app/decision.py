"""Live five-stage decision pipeline for ONE incoming article, reusing the validated historical modules.

Returns a full "decision journey" (inputs, scores, calculations, status). News text is treated as untrusted DATA:
it is matched against fixed regex rules; nothing from an article is ever executed or passed to an LLM with tool access.
"""
import re
from functools import lru_cache

import numpy as np
import pandas as pd

from anchorline import classify as C
from anchorline import decide as D
from anchorline import engine as E
from anchorline import features as F
from anchorline.common import OUT
from anchorline.funnel import MIN_N
from anchorline import data as DATA

from . import brain, safety


# ---------------------------------------------------------------- config -> module weights
def apply_config(cfg: dict) -> None:
    def vals(d):
        return list(d.values())
    s1, s2, s3, s4 = cfg["stage1"], cfg["stage2"], cfg["stage3"], cfg["stage4"]
    C.W_NEWS.update(dict(zip(["credibility", "significance", "relevance", "confirmation", "freshness"], vals(s1["news_rubric"]))))
    F.W_QUALITY.update(dict(zip(["growth_rev", "growth_eps", "profit", "cashflow", "debt", "valuation", "sector"], vals(s2["company_rubric"]))))
    D.EVENT_W.update(dict(zip(["ev_impact", "ev_surprise", "ev_history", "ev_persist", "ev_market"], vals(s2["event_rubric"]))))
    F.W_RISK.update(dict(zip(["volatility", "liquidity", "company", "market", "portfolio", "execution"], vals(s3["risk_rubric"]))))
    D.BUY_W.update(dict(zip(["news", "invest", "profit", "riskadj", "entry"], vals(s4["buy_rubric"]))))


def engine_config(cfg: dict) -> E.Config:
    s2, s3, s4, s5 = cfg["stage2"], cfg["stage3"], cfg["stage4"], cfg["stage5"]
    t = s4["tiers"]
    return E.Config(name=f"brain_v{cfg.get('_version')}", company_bands=(s2["bands"]["high"], s2["bands"]["medium"]),
                    event_bands=(s2["bands"]["high"], s2["bands"]["medium"]),
                    buy_cuts=(s4["buy_cuts"]["full"], s4["buy_cuts"]["standard"], s4["buy_cuts"]["wait"]),
                    risk_cuts=(s3["risk_bands"]["low_max"], s3["risk_bands"]["moderate_max"], s3["risk_bands"]["elevated_max"]),
                    entry_mode=s4["entry_mode"], exit_name=s5["selected_strategy"], min_hist_n=s2["min_comparable_events"],
                    tiers=(t["Full"], t["Standard"], t["Reduced"], t["Limited"]))


# ---------------------------------------------------------------- history lookup (prior outcomes only)
@lru_cache(maxsize=1)
def _history(entry_mode: str, exit_name: str) -> pd.DataFrame:
    mat = pd.read_parquet(OUT / "_sim_matrix.parquet")
    feats = pd.read_parquet(OUT / "_cands_features.parquet", columns=["event_id", "source", "event_category", "event_subcategory", "sentiment"])
    m = mat[(mat.entry_mode == entry_mode) & (mat.exit_strategy == exit_name) & (~mat.research_only)].drop(columns=["source"]).merge(feats, on="event_id")
    m = m[m.sentiment == "positive"]
    from . import identity
    bad = identity.quarantined_events()
    if bad:  # contaminated comparables: trades whose ticker tag was uncertain are removed from every statistic
        keep = [(e, y) not in bad for e, y in zip(m.event_id, m.symbol)]
        m = m[keep]
    return m


def comparable_stats(source: str, cat: str, sub: str, entry_mode: str, exit_name: str, min_n: int, k: float) -> dict:
    h = _history(entry_mode, exit_name)
    glob = h[h.source == source]
    for name, g in (("source+category+subcategory", glob[(glob.event_category == cat) & (glob.event_subcategory == sub)]),
                    ("source+category", glob[glob.event_category == cat]), ("source", glob)):
        if len(g) >= min_n:
            x = g.net_return.values
            gm = glob.net_return.mean() if len(glob) else 0.0
            boot = np.random.default_rng(1).choice(x, size=(1000, len(x))).mean(1)
            e = (len(x) * x.mean() + k * gm) / (len(x) + k)
            reason = g.exit_reason.values
            return {"group": name, "fallback_level": ["source+category+subcategory", "source+category", "source"].index(name) + 1, "shrinkage_k": k, "min_comparable_events": min_n,
                    "comparison_set": "positive-sentiment past events only, quarantined tickers removed", "event_ids": [str(v) for v in g.event_id.values[:200]],
                    "evidence_kind": "enough similar events", "n": int(len(x)), "exp_net": float(e), "raw_mean": float(x.mean()),
                    "ci_low": float(np.percentile(boot, 2.5)), "ci_high": float(np.percentile(boot, 97.5)),
                    "p_loss": float((x < 0).mean()), "p_target": float((reason == "target").mean()),
                    "p_stop": float(np.isin(reason, ["stop", "stop_gap", "trail"]).mean()),
                    "avg_mfe": float(g.mfe.mean()), "avg_mae": float(g.mae.mean()), "median_hold_days": float(g.hold_days.median()),
                    "exp_ret_1d": float(g.ret_day1.mean()), "exp_ret_2d": float(g.ret_day2.mean()), "exp_ret_3d": float(g.ret_day3.mean())}
    return {"group": "none", "fallback_level": None, "n": int(len(glob)), "exp_net": None, "min_comparable_events": min_n,
            "evidence_kind": f"INSUFFICIENT EVIDENCE: fewer than {min_n} similar past events at every fallback level (this is not a finding that they lost money)"}


@lru_cache(maxsize=1)
def _aliases():
    return C.aliases()


# ---------------------------------------------------------------- stage 1
def classify_one(a: dict, legacy: bool = False, trial: dict = None) -> dict:
    """a: {id, symbol, headline, summary, content, source, url, created_at}."""
    sym = a["symbol"]
    head, summ, cont = a.get("headline") or "", a.get("summary") or "", a.get("content") or ""
    text = f"{head}. {summ}"
    reject = []
    if not a.get("created_at"):
        reject.append("missing original publication timestamp")
    cat, sub, matched = "Unknown", "Unknown", False
    deal = (not legacy) and bool(re.search(r"\b(acquir\w*|acquisition|merger|joint venture|divest\w*)\b", head, re.I)) and not re.search(r"price target|upgrades?|downgrades?|analyst|to present|conference", head, re.I)
    if C.OTHER.search(head) and not deal:
        if legacy:
            cat, sub = "Other", "Non-event (analyst note, schedule, conference)"
    else:
        for c, nm, rx in C.CAT:
            if rx.search(head) or rx.search(summ):
                cat, sub, matched = c, nm, True
                for sn, srx in C.SUBCAT.get(c, []):
                    if re.search(srx, text, re.I):
                        sub = sn; break
                break
    if not legacy and not matched:
        cat, sub = "Unclassified", "Unclassified"
    secondary = [c for c, nm, rx in C.CAT if c != cat and (rx.search(head) or rx.search(summ))]
    p = len(C.POS.findall(head)) * 2 + len(C.POS.findall(summ))
    n = len(C.NEG.findall(head)) * 2 + len(C.NEG.findall(summ))
    sent = "mixed" if p and n and abs(p - n) <= 1 else "positive" if p > n else "negative" if n > p else "neutral"
    from . import identity
    ident = identity.check(sym, head, summ)
    if ident["status"] != "CONFIRMED":
        reject.append("entity uncertain: " + ident["reason"])
    names = _aliases().get(sym, [])
    in_head = any(x in head.lower() for x in names) or (len(sym) > 1 and bool(re.search(rf"\b{re.escape(sym)}\b", head)))
    in_text = any(x in (text + " " + cont).lower() for x in names)
    relevance = 100 if in_head else 60 if in_text else 15
    if not (in_head or in_text):
        reject.append("incorrect ticker mapping")
    rumor = bool(C.RUMOR.search(text))
    conf = 15 if rumor else 55 if C.HEDGED.search(head) else 100 if C.OFFICIAL.search(head) else 70
    if rumor:
        cred = 0; reject.append("unverified rumor")
    elif in_head and C.OFFICIAL.search(head) and not re.search(r"analyst|rating|price target", head, re.I):
        cred = 95
    else:
        cred = 60
    trial = trial or {}
    pub = None
    if not legacy:
        from . import eligibility as _el
        pub = _el.publisher(a.get("url"), [t for n_ in names for t in n_.split() if len(t) > 3])
        if trial.get("source"):
            cred = 0 if rumor else pub["score"]
    assessment = None
    if not legacy:
        from . import eligibility
        assessment = eligibility.assess(a, cat, sub, matched, sent, ident["status"] == "CONFIRMED", in_head, rumor, bool(C.OFFICIAL.search(head)), tag_names=names)
        if assessment.get("category_override"):          # the article itself cites a separate verifiable development: assess THAT on its own evidence
            cat, sub = assessment["category_override"], assessment["subcategory_override"]
            snip = assessment["separate_development"]["evidence"]
            p2, n2 = len(C.POS.findall(snip)), len(C.NEG.findall(snip))
            sent = "positive" if p2 > n2 else "negative" if n2 > p2 else "neutral"
        elif assessment["label"] == "Other event":
            cat, sub = "Other event", assessment["kind"]
        elif assessment["label"] == "Unclassified":
            cat, sub = "Unclassified", "Unclassified"
        if assessment.get("sentiment_override"):
            sent = assessment["sentiment_override"]
    sig = C.SIG_BASE.get((cat, sub), C.CAT_BASE.get(cat, 15))
    if assessment and assessment.get("significance") is not None and cat in ("Other event", "Unclassified"):
        sig = assessment["significance"]
    amt = C.parse_money(text + " " + cont[:300])
    ratio = None
    if cat == "B" and amt:
        try:
            rev = C.revenue_asof(_rev().get(sym, []), str(a["created_at"])[:10])
            ratio = (amt / rev) if rev else None
        except Exception:
            ratio = None
        if ratio is not None:
            sig += 40 if ratio >= .10 else 30 if ratio >= .05 else 20 if ratio >= .03 else 10 if ratio >= .01 else 0
    if legacy:
        if cat == "Other":
            sig = 10; reject.append("non-event category (outside five primary categories)")
        if cat == "Unknown":
            reject.append("category unknown")
    elif assessment and assessment.get("skip_reason"):
        reject.append(assessment["skip_reason"])          # the specific missing fact, not the category label, is what stops the event
    sig = min(sig, 100)
    W = C.W_NEWS
    fresh, age_h = 100, None
    try:
        t_pub = pd.Timestamp(a["created_at"]).tz_convert("UTC") if pd.Timestamp(a["created_at"]).tzinfo else pd.Timestamp(a["created_at"], tz="UTC")
        t_dec = pd.Timestamp(a.get("decision_time") or pd.Timestamp.now(tz="UTC"))
        t_dec = t_dec.tz_convert("UTC") if t_dec.tzinfo else t_dec.tz_localize("UTC")
        age_h = max((t_dec - t_pub).total_seconds() / 3600.0, 0.0)
    except Exception:
        age_h = None
    if trial.get("freshness") and age_h is not None:
        from . import eligibility as _el2
        fresh = _el2.freshness_trial(age_h)
    score = W["credibility"] * cred + W["significance"] * sig + W["relevance"] * relevance + W["confirmation"] * conf + W["freshness"] * fresh
    margin = abs(p - n)
    confidence = round(min(1.0, 0.35 * matched + 0.25 * (relevance >= 60) + 0.2 * min(margin, 3) / 3 + 0.2 * (not rumor)), 2)
    return {"category": cat, "subcategory": sub, "secondary_categories": secondary, "sentiment": sent, "sentiment_evidence": {"positive_hits": p, "negative_hits": n},
            "credibility": cred, "materiality": sig, "relevance": relevance, "confirmation": conf, "freshness": fresh, "article_age_hours": None if age_h is None else round(age_h, 2),
            "publisher": pub, "inputs_in_effect": {"credibility": "publisher identity table" if trial.get("source") else "v1 rule (95 official-sounding headline / 60 / 0 rumour)",
                                                  "freshness": "trial schedule by article age" if trial.get("freshness") else "v1 constant 100 (no effect)"},
            "news_score": round(score, 1), "deal_value_usd": amt, "deal_to_revenue_ratio": ratio,
            "classification_confidence": confidence, "confidence_note": "heuristic rule-match strength, UNCALIBRATED (audited accuracy 74% category / 79% sentiment)",
            "identity": ident, "mandatory_rejections": reject, "eligibility": assessment}


@lru_cache(maxsize=1)
def _rev():
    f = pd.read_parquet(OUT / "06_company_fundamentals.parquet", columns=["symbol", "metric", "unit", "form", "period_start", "period_end", "filed", "value"])
    return C.ttm_revenue(f)


# ---------------------------------------------------------------- full journey
def run_pipeline(a: dict, market: dict, portfolio: safety.Portfolio, cfg: dict, recent_negative_news: int = 0, contradictory: bool = False, legacy: bool = False, trial: dict = None, promotion: dict = None, score_cap: dict = None) -> dict:
    """market: {price(last/ask), bid, ask, spread_pct, data_age_s, prev_close, halted}. Returns the decision journey."""
    apply_config(cfg)
    ecfg = engine_config(cfg)
    j = {"config_version": cfg.get("_version"), "event_id": f"NEWS-{a['id']}", "symbol": a["symbol"], "inputs": {k: a.get(k) for k in ("headline", "source", "url", "created_at")}}
    s1 = classify_one(a, legacy=legacy, trial=trial)
    j["stage1"] = s1
    s1["effective_gate"] = {"configured_bands": [[b["min"], b["decision"]] for b in cfg["stage1"]["decision_bands"]], "applied": ("score >= 65 advances; 50 to <65 waits; below 50 skipped (configured bands)" if (trial or {}).get("bands") else "score >= 50 advances (v1 actual gate; the 65/80 bands label but do not stop events)")}
    bands = cfg["stage1"]["decision_bands"]
    s1["decision"] = "Reject (mandatory)" if s1["mandatory_rejections"] else next(b["decision"] for b in bands if s1["news_score"] >= b["min"])
    if contradictory:
        s1["mandatory_rejections"].append("contradictory material news within 24h")
        s1["decision"] = "Reject (mandatory)"
    if s1.get("identity", {}).get("status") == "QUARANTINED":
        return _finish(j, "QUARANTINED_ENTITY", "ticker tag not verified (" + s1["identity"]["rule"] + "): " + s1["identity"]["reason"], stage="stage1")
    in_headline = s1.get("relevance", 0) >= 100
    ok_cats = list("ABCD") if legacy else list("ABCD") + ["Other event", "Unclassified"] + (["E"] if in_headline else [])      # macro advances only with a company named in the headline
    if s1["mandatory_rejections"] or s1["category"] not in ok_cats:
        return _finish(j, "REJECTED_LOW_SCORE", "; ".join(s1["mandatory_rejections"]) or "macro news (category E) is not specific to one company", stage="stage1")
    if (s1["sentiment"] != "positive") if legacy else (s1["sentiment"] == "negative"):       # revised: sentiment is an input; only clearly negative news is skipped (long-only is a strategy choice)
        return _finish(j, "REJECTED_LOW_SCORE", f"long-only engine: sentiment is {s1['sentiment']}", stage="stage1")
    if s1["news_score"] < cfg["stage1"]["decision_bands"][2]["min"]:
        return _finish(j, "REJECTED_LOW_SCORE", "news score below 50", stage="stage1")
    if (trial or {}).get("bands") and s1["news_score"] < cfg["stage1"]["decision_bands"][1]["min"]:
        return _finish(j, "WAITING_CONFIRMATION", f"news score {s1['news_score']} is in the 'wait for additional confirmation' band (50 to <65)", stage="stage1")
    # ---- data availability
    uni = DATA.universe().set_index("symbol")
    j["eligibility_fields"] = {
        "company_eligibility": {"status": "eligible" if s1["identity"]["status"] == "CONFIRMED" else "not confirmed", "rule": "ticker confirmed as the company in the news by the identity check"},
        "research_coverage": {"status": "covered" if a["symbol"] in uni.index else "Insufficient historical data", "rule": "has history in the 98-stock research set (needed for the company score and similar-event statistics)"},
        "news_classification": {"category": s1["category"], "subcategory": s1["subcategory"]}}
    if a["symbol"] not in uni.index:
        return _finish(j, "BLOCKED_MISSING_DATA", "Insufficient historical data: this company is not in the 98-stock research set", stage="stage2")
    sector, etf = uni.loc[a["symbol"], "sector"], uni.loc[a["symbol"], "sector_etf"]
    today = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
    cq = F.company_quality(a["symbol"], today, sector, etf)
    rc = F.risk_components(a["symbol"], today, cq, recent_negative_news)
    if not np.isfinite(cq["company_score"]) or not np.isfinite(rc["atr_pct"]) or not np.isfinite(rc["adv_usd"]):
        return _finish(j, "BLOCKED_MISSING_DATA", "company score / ATR / ADV unavailable", stage="stage2")
    # ---- stage 2
    cs = comparable_stats("news", s1["category"], s1["subcategory"], ecfg.entry_mode, ecfg.exit_name, ecfg.min_hist_n, cfg["stage2"]["shrinkage_k"])
    row = pd.DataFrame([{**cq, **rc, "event_id": j["event_id"], "symbol": a["symbol"], "source": "news", "event_category": s1["category"],
                         "event_subcategory": s1["subcategory"], "sentiment": "positive", "news_score": s1["news_score"], "score_sig": s1["materiality"],
                         "event_time_utc": pd.Timestamp(a["created_at"]), "exp_net": cs.get("exp_net", np.nan) if cs.get("exp_net") is not None else np.nan,
                         "hist_n": cs["n"], "disp": (market["price"] / market["prev_close"] - 1) if market.get("prev_close") else np.nan,
                         "entry_open": market["price"], "price": market["price"] if market.get("price") else rc["price"]}])
    row = D.score(row, ecfg)
    if score_cap and score_cap.get("event_score") is not None:     # a recheck can never raise the event score above the one that formed the original story (a price move alone does not validate it)
        capped = min(float(row.iloc[0].event_score), float(score_cap["event_score"]))
        row["event_score"] = capped
        row["invest_score"] = 0.5 * row.company_score.fillna(0) + 0.5 * row.event_score
        row["event_band"] = row.event_score.apply(lambda x: E.band(x, ecfg.event_bands))
        row["stage2_decision"] = [E.stage2_matrix(a_, b_) for a_, b_ in zip(row.company_band, row.event_band)]
    row = D.gates(row, ecfg)
    r = row.iloc[0]
    j["stage2"] = {"company_score": float(cq["company_score"]), "company_parts": {k: (None if not np.isfinite(v) else round(float(v), 1)) for k, v in cq.items() if k.startswith("cq_")},
                   "distressed": bool(cq["distressed"]), "event_score": float(r.event_score),
                   "event_parts": {k: (None if not np.isfinite(r[k]) else round(float(r[k]), 1)) for k in ("ev_impact", "ev_surprise", "ev_history", "ev_persist", "ev_market")},
                   "company_band": r.company_band, "event_band": r.event_band, "matrix_decision": r.stage2_decision, "comparable": cs,
                   "investment_score": float(r.invest_score)}
    parts = {k: (None if not np.isfinite(r[k]) else float(r[k])) for k in ("ev_impact", "ev_surprise", "ev_history", "ev_persist", "ev_market")}
    j["stage2"]["event_weights"] = D.effective_event_weights(parts)
    if j["stage2"]["event_weights"]["missing"]:
        j["stage2"]["missing_inputs"] = [{"input": m_, "why": "expectations (consensus) are not observable for general news; the other inputs are re-weighted proportionally"} for m_ in j["stage2"]["event_weights"]["missing"]]
    j["stage2"]["inputs_as_of"] = {"company_and_price_data_end": str(getattr(DATA, "last_date", lambda: None)() if hasattr(DATA, "last_date") else "see research pack"), "note": "daily bars, fundamentals and VIX come from the research pack, not live"}
    if cs.get("exp_net") is not None:
        j["stage2"]["comparable"]["evidence_kind"] = "historically unprofitable" if cs["exp_net"] <= 0 else "historically profitable after costs"
    j["stage2"]["history_used_in"] = ["Stage 2 event score (25% weight)", "Stage 2 gate: expected net return must be above 0", "Stage 4 buy score (25% weight via profit score)"]
    if cs.get("exp_net") is None:
        return _finish(j, "BLOCKED_INSUFFICIENT_EVIDENCE", f"only {cs['n']} comparable events (need {ecfg.min_hist_n}); this is NOT evidence of losses", stage="stage2")
    # priced-in analysis
    j["stage2"]["priced_in"] = {"prev_close": market.get("prev_close"), "first_executable_price": market["price"],
                                "initial_gap": (market["price"] / market["prev_close"] - 1) if market.get("prev_close") else None}
    promoted = None
    if promotion and r.stage2_decision in ("Wait", "Reject") and s1["identity"]["status"] == "CONFIRMED" and not bool(cq["distressed"]) \
            and float(cq["company_score"]) >= promotion["min_company"] and float(r.event_score) >= promotion["min_event"]:
        promoted = {"rule": f"TRIAL: verified company-specific event with company score >= {promotion['min_company']:.0f} and event score >= {promotion['min_event']:.0f} may advance to Risk when the only blocker is the matrix",
                    "matrix_before": r.stage2_decision, "company_band": r.company_band, "event_band": r.event_band, "still_required": ["expected net return after costs > 0", f"at least {ecfg.min_hist_n} comparable past events", "Risk and execution checks"]}
        j["stage2"]["promotion"] = promoted
    if r.stage2_decision == "Wait" and not promoted:
        return _finish(j, "WAITING_CONFIRMATION", f"investment matrix: Wait (company {r.company_band}/event {r.event_band})", stage="stage2")
    if not promoted and r.stage2_decision not in ("Priority candidate", "Standard candidate", "Candidate with additional checks"):
        return _watch_or(j, cfg, s1, cq, r, "REJECTED_LOW_SCORE", f"investment matrix: {r.stage2_decision} (company {r.company_band}/event {r.event_band})")
    if not (cs["exp_net"] > 0):
        return _watch_or(j, cfg, s1, cq, r, "REJECTED_NEGATIVE_EXPECTANCY", f"expected net return {cs['exp_net']*100:.3f}% from {cs['n']} comparable events (CI {cs['ci_low']*100:.2f}% to {cs['ci_high']*100:.2f}%)")
    # ---- stage 3 (risk) with live spread
    strat = cfg["stage5"]["strategies"][cfg["stage5"]["selected_strategy"]]
    prop = safety.Proposal(a["symbol"], sector, market["price"], 0.0, strat["stop"], rc["adv_usd"], market.get("spread_pct"), market.get("data_age_s"), market.get("halted", False))
    ratio = max([0.0] + [p["value"] for p in portfolio.positions]) / max(portfolio.equity, 1)
    port_risk = float(np.clip((len(portfolio.positions) / 10 - .5) / .5, 0, 1) * 100)
    risk_total = float(r.risk_static + F.W_RISK["portfolio"] * port_risk)
    rclass = E.risk_class(risk_total, ecfg.risk_cuts)
    j["stage3"] = {"components": {k: round(float(v), 1) for k, v in rc.items() if k.startswith("risk_")}, "portfolio_risk": port_risk,
                   "risk_score": round(risk_total, 1), "class": rclass,
                   "volatility": {"atr_pct": rc["atr_pct"], "indicative_3d_vol": float(rc["atr_pct"] * np.sqrt(3)),
                                  "note": "ATR x sqrt(3): indicative only; gaps, earnings and correlation can violate the scaling"},
                   "liquidity": {"adv_usd": rc["adv_usd"], "spread_pct": market.get("spread_pct")}, "market": {"vix": rc["vix"], "spy_ret5": rc["spy_ret5"]}}
    if rclass in ("Elevated", "High"):
        return _finish(j, "REJECTED_RISK", f"risk class {rclass} (score {risk_total:.0f})", stage="stage3")
    # ---- stage 4
    row["entry_quality"] = E.entry_quality(market["price"], market["prev_close"] or market["price"])
    rs = D.final_rescore(next(row.itertuples()), port_risk, ecfg)
    risk, rclass2, buy, action = rs
    tier = ecfg.tiers
    pct = E.tier_alloc(action, tier)
    sizing = safety.size_position(pct, portfolio, prop, rc["adv_usd"])
    prop.notional = sizing["final_notional"]
    violations = safety.check_order(portfolio, prop) if sizing["final_notional"] > 0 else ["position sizing cannot satisfy risk limits"]
    j["stage4"] = {"buy_score": round(float(buy), 1), "buy_parts": {"news": s1["news_score"], "investment": round(float(r.invest_score), 1), "profit": round(float(r.profit_score), 1),
                                                                    "risk_adjusted": round(100 - risk, 1), "entry": round(float(row.iloc[0].entry_quality), 1)},
                   "action": action, "allocation_pct": pct, "sizing": sizing, "target_price": market["price"] * (1 + strat["target"]),
                   "stop_price": market["price"] * (1 - strat["stop"]), "strategy": cfg["stage5"]["selected_strategy"], "safety_violations": violations}
    if action in ("Reject",):
        return _finish(j, "REJECTED_LOW_SCORE", f"buy matrix: Reject (buy {buy:.0f}, risk {rclass2})", stage="stage4")
    if action == "Wait":
        return _finish(j, "WAITING_CONFIRMATION", f"buy matrix: Wait (buy {buy:.0f}, risk {rclass2})", stage="stage4")
    if violations:
        return _finish(j, "REJECTED_RISK", "; ".join(violations), stage="stage4")
    return _finish(j, "QUALIFIED", f"{action} allocation, {sizing['shares']} shares", stage="stage4")


WATCH_DEFAULTS = {"min_company": 50.0, "min_event": 47.0, "min_news": 65.0}


def watch_ok(news_score, company_score, event_score, distressed, cfg=None):
    """Relaxed research SHORTLIST (watchlist): positive-news events whose company and event scores clear lenient floors. It is NOT a trade signal."""
    w = {**WATCH_DEFAULTS, **((cfg or {}).get("stage2", {}).get("watchlist") or {})}
    return (not distressed) and news_score >= w["min_news"] and company_score >= w["min_company"] and event_score >= w["min_event"]


def _watch_or(j, cfg, s1, cq, r, status, reason):
    """Stage-2 rejection that still clears the lenient shortlist floors becomes WATCHLIST. The strict gates (matrix, positive expected net return, risk,
    safety limits) are untouched, so nothing on the watchlist can be traded: it only shows what the engine is following and why it is not trade-ready."""
    if watch_ok(s1["news_score"], float(cq["company_score"]), float(r.event_score), bool(cq["distressed"]), cfg):
        return _finish(j, "WATCHLIST", f"shortlisted for research (company {float(cq['company_score']):.0f}, event {float(r.event_score):.0f}); NOT trade-ready: {reason}", stage="stage2")
    return _finish(j, status, reason, stage="stage2")


def _finish(j, status, reason, stage):
    j["status"], j["reason"], j["final_stage"] = status, reason, stage
    return j
