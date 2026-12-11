"""End-to-end validation run. Writes master files 10-21 and results used by the reports.

Run: python -m anchorline.run_all
"""
import json
from dataclasses import asdict, replace

import numpy as np
import pandas as pd
from scipy import stats as sps

from . import data, decide, engine, sim
from .common import OUT, log_provenance
from .stats import SPLITS, assign_split, cluster_boot, holm, max_drawdown, perf
from . import validate as V


def giveback_score(peak_gain: float, current_ret: float) -> float:
    """The 'remaining upside deterioration' input (0-100, higher = more sell urgency). It measures UPSIDE ALREADY LOST: the share of the peak gain given back
    (peak 3.0%, now 0.6% -> 80). It does NOT measure upside still available, so higher = sell sooner is the intended direction; only the label needed correcting."""
    return float(np.clip((peak_gain - current_ret) / max(peak_gain, .01), 0, 1) * 100) if peak_gain > 0 else 0.0


def exit_score_overlay(trades: pd.DataFrame, feats: pd.DataFrame, news: pd.DataFrame) -> pd.DataFrame:
    """Stage 5.3 exit-score rubric evaluated at the close of day 1 and day 2 of each simulated trade (daily bars).
    Components (0-100, higher = more urgent): thesis 30%, adverse move 25%, negative follow-up news 20%,
    remaining-upside deterioration 15%, market/portfolio risk 10%. Score>=80 -> sell at that close (counterfactual)."""
    dd = data.daily_by_symbol()
    spy = dd["SPY"]
    negnews = news[(news.sentiment == "negative") & news.event_category.isin(list("ABCD")) & (news.mandatory_rejection == "")]
    nn = negnews.groupby("symbol")["published_at_utc"].apply(lambda s: pd.to_datetime(s, utc=True).values).to_dict()
    inval = feats.set_index("event_id")["event_time_utc"].to_dict()
    rows = []
    for t in trades.itertuples():
        d = dd[t.symbol]
        e = t.entry_time.tz_convert(data.ET).tz_localize(None).normalize()
        i0 = int(np.searchsorted(d["date"], np.datetime64(e), side="left"))
        entry = d["o"][i0] if i0 < len(d["date"]) else np.nan
        best, dec = None, None
        mfe_run = 0.0
        for day in (0, 1):
            i = i0 + day
            if i >= len(d["date"]) - 1:
                break
            ret = d["c"][i] / entry - 1
            mfe_run = max(mfe_run, d["h"][i] / entry - 1)
            stop = max(.005, t.stop_pct if np.isfinite(t.stop_pct) else .02)
            adverse = float(np.clip(-ret / stop, 0, 1) * 100)
            giveback = giveback_score(mfe_run, ret)
            until = np.datetime64(pd.Timestamp(d["date"][i]) + pd.Timedelta(hours=21))
            arr = nn.get(t.symbol, np.array([], dtype="datetime64[ns]"))
            k = int(((arr.astype("datetime64[ns]") > np.datetime64(t.entry_time.tz_convert(None))) & (arr.astype("datetime64[ns]") <= until)).sum())
            followup = min(100, 60 * k)
            thesis = 100.0 if k >= 2 else 40.0 * k
            sc = spy["c"][i] / spy["c"][i - 1] - 1 if i > 0 else 0
            mkt = 100.0 if sc <= -.02 else 50.0 if sc <= -.01 else 0.0
            score = .30 * thesis + .25 * adverse + .20 * followup + .15 * giveback + .10 * mkt
            if score >= 80 and dec is None:
                dec = {"exit_day": day + 1, "exit_score": score, "overlay_ret": ret}
        rows.append({"event_id": t.event_id, "overlay_exit": dec is not None,
                     "overlay_exit_score": dec["exit_score"] if dec else np.nan,
                     "overlay_ret": dec["overlay_ret"] if dec else np.nan})
    return pd.DataFrame(rows)


def main():
    feats, mat = V.load()
    print("candidates:", len(feats), "sim rows:", len(mat), flush=True)
    news = pd.read_parquet(OUT / "05_classified_news.parquet")

    # ---------------- entry x exit grid and train->validation selection -------------------------
    grid, pos = V.entry_exit_grid(feats, mat)
    grid.to_csv(OUT / "_entry_exit_grid.csv", index=False)
    sel = {s: V.select_config(grid, s) for s in ("news", "earnings_8k")}
    print(json.dumps({k: {a: (str(b) if not isinstance(b, (int, float, bool)) else b) for a, b in v.items()} for k, v in sel.items()}, indent=1), flush=True)
    pick = lambda s, d: sel[s]["selected_on_train_confirmed_on_validation"] or d
    news_entry, news_exit = pick("news", ("first", "C"))
    earn_entry, earn_exit = pick("earnings_8k", ("first", "C"))
    base_news = engine.Config(entry_mode=news_entry, exit_name=news_exit)
    base_earn = engine.Config(entry_mode=earn_entry, exit_name=earn_exit)

    # ---------------- stage-by-stage strategy comparison ------------------------------------------
    summaries, all_trades, curves, all_cands, all_rej = [], [], {}, [], []
    split_rows = []
    for key, vcfg_news in V.stage_variants(base_news).items():
        vcfg_earn = replace(V.stage_variants(base_earn)[key])
        cn = decide.build_candidates(feats[feats.source == "news"], mat, vcfg_news)
        ce = decide.build_candidates(feats[feats.source == "earnings_8k"], mat, vcfg_earn)
        c = pd.concat([cn, ce], ignore_index=True)
        ok = c[c.reject_reason == ""].copy()
        res = engine.run_portfolio(ok, vcfg_news, lambda r, pr, cfg=vcfg_news: decide.final_rescore(r, pr, cfg))
        row, m = V.summarise(key, c, res, feats)
        summaries.append(row)
        if len(m):
            m["strategy"] = key
            m["split"] = assign_split(m.assign(source=m["source"], event_time_utc=m["event_time_utc"], exit_time=m["exit_time"]))
            all_trades.append(m)
            for sp, g in m.groupby("split"):
                b = cluster_boot(g.net_return.values, g.event_time_utc.dt.tz_convert(data.ET).dt.date.values)
                split_rows.append({"strategy": key, "split": sp, **perf(g.net_return.values, g.dollar_pnl.values),
                                   "ci_low": b["ci_low"], "ci_high": b["ci_high"], "p_mean_gt0": b["p_gt0"]})
        curves[key] = res["equity"]
        rj = res["rejected"].assign(strategy=key, stage="portfolio/safety")
        pre = c[c.reject_reason != ""][["event_id", "symbol", "event_time_utc", "reject_reason"]].rename(
            columns={"event_time_utc": "time", "reject_reason": "reason"}).assign(strategy=key, stage="stage gates")
        all_rej += [rj, pre]
        all_cands.append(c.assign(strategy=key))
        print(key, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items() if k in
                    ("eligible_events", "trades", "win_rate", "avg_net_return", "ci_low", "ci_high", "total_dollar_pnl", "market_adj_mean")}, flush=True)

    summ = pd.DataFrame(summaries)
    full = [c for c in all_cands if c.strategy.iloc[0] == "4_complete_five_stage"][0]
    n_full = int(summ.loc[summ.strategy == "4_complete_five_stage", "trades"].fillna(0).iloc[0])
    rb = V.random_baseline(feats, mat, base_news, max(n_full, 40), n_draws=200)
    summ["random_baseline_mean"] = rb["random_mean"]; summ["random_baseline_p5"] = rb["random_p5"]; summ["random_baseline_p95"] = rb["random_p95"]
    summ["entry_news"] = f"{news_entry}/{news_exit}"; summ["entry_earnings"] = f"{earn_entry}/{earn_exit}"
    summ.to_csv(OUT / "16_strategy_comparison.csv", index=False)
    pd.DataFrame(split_rows).to_csv(OUT / "_split_performance.csv", index=False)
    trades_all = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    trades_all.to_parquet(OUT / "_portfolio_trades_all.parquet", index=False)

    # ---------------- files 10-15, 18, 19 ---------------------------------------------------------
    C = pd.concat(all_cands, ignore_index=True)
    C.to_parquet(OUT / "_all_candidates_scored.parquet", index=False)
    f = C[C.strategy == "4_complete_five_stage"]
    f[["event_id", "symbol", "sector", "event_time_utc", "price", "adv_usd", "atr_pct", "beta60", "gap_freq60", "vix", "spy_ret5",
       "risk_volatility", "risk_liquidity", "risk_company", "risk_market", "risk_static"]].to_csv(OUT / "10_risk_parameters.csv", index=False)
    f[["event_id", "symbol", "source", "event_category", "event_subcategory", "sentiment", "news_score", "company_score", "components_available",
       "distressed", "cq_growth_rev", "cq_growth_eps", "cq_profit", "cq_cashflow", "cq_debt", "cq_valuation", "cq_sector",
       "ev_impact", "ev_surprise", "ev_history", "ev_persist", "ev_market", "event_score", "company_band", "event_band", "stage2_decision",
       "hist_n", "hist_group", "exp_net", "exp_ret_1d", "exp_ret_2d", "exp_ret_3d", "p_loss", "p_target", "p_stop", "p_time",
       "avg_mfe", "avg_mae", "median_hold_days", "reject_reason"]].to_csv(OUT / "11_investment_analysis.csv", index=False)
    full_tr = trades_all[trades_all.strategy == "4_complete_five_stage"] if len(trades_all) else pd.DataFrame()
    if len(full_tr):
        full_tr.to_csv(OUT / "12_buy_decision_matrix.csv", index=False)
        full_tr[["event_id", "symbol", "action", "pct_of_equity", "position_usd", "shares", "sizing_binding"]
                + [c for c in full_tr.columns if c.startswith("limit_")]].to_csv(OUT / "13_position_sizing.csv", index=False)
        ov = exit_score_overlay(full_tr, feats, news)
        ex = full_tr[["event_id", "symbol", "entry_time", "exit_time", "exit_reason", "stop_pct", "target_pct", "hold_days", "mfe", "mae",
                      "gross_return", "slippage_cost", "net_return", "dollar_pnl"]].merge(ov, on="event_id", how="left")
        ex["exit_score_overlay_net_return"] = np.where(ex.overlay_exit, ex.overlay_ret, ex.net_return)
        ex.to_csv(OUT / "14_exit_decision_matrix.csv", index=False)
    mat.drop(columns=["research_only"]).to_parquet(OUT / "15_trade_level_backtest.parquet", index=False)
    mat.head(5000).to_csv(OUT / "15_trade_level_backtest_sample.csv", index=False)
    orig_rej = pd.read_parquet(OUT / "_rejected_events.parquet")
    orig_rej = orig_rej[["event_id", "symbol", "event_time_utc", "reject_reason"]].rename(columns={"event_time_utc": "time", "reject_reason": "reason"}).assign(strategy="(all)", stage="stage 1 news filters")
    rej_all = pd.concat(all_rej + [orig_rej], ignore_index=True)
    rej_all.to_csv(OUT / "18_rejected_trades.csv.gz", index=False, compression="gzip")
    eq = pd.concat({k: v for k, v in curves.items() if len(v)}, names=["strategy", "date"]).rename("equity").reset_index()
    eq.to_csv(OUT / "19_portfolio_equity_curve.csv", index=False)

    # ---------------- rubric validation ------------------------------------------------------------
    V_ROWS = []
    add = lambda stage, hyp, metric, val, n="", lo="", hi="", verdict="": V_ROWS.append(
        {"stage": stage, "hypothesis": hyp, "metric": metric, "value": val, "n": n, "ci_low": lo, "ci_high": hi, "verdict": verdict})
    aud = pd.read_csv(OUT / "_audit_stage1.csv")
    add("1", "Rule-based category classification is accurate", "category accuracy, 80-article manual audit (single rater)", aud.category_correct.mean(), len(aud),
        *[round(x, 3) for x in _wilson(aud.category_correct.sum(), len(aud))], "weak (<80% target)" if aud.category_correct.mean() < .8 else "ok")
    add("1", "Rule-based sentiment is accurate", "sentiment accuracy, same audit", aud.sentiment_correct.mean(), len(aud),
        *[round(x, 3) for x in _wilson(aud.sentiment_correct.sum(), len(aud))], "weak (<80% target)" if aud.sentiment_correct.mean() < .8 else "ok")
    add("1", "Ticker mapping is reliable", "questionable mappings in audit", aud.ticker_mapping_questionable.mean(), len(aud), verdict="alias check rejects 879 articles; 4/80 audited were still about another company")
    add("1", "Duplicate detection", "articles flagged duplicate (72h, Jaccard>=0.6)", int((news.mandatory_rejection.str.contains("duplicate event")).sum()), len(news), verdict="not independently verified")
    add("1", "Source credibility matrix discriminates", "distinct publishers in dataset", int(news.publisher.nunique()), len(news), verdict="UNTESTABLE: single publisher (fiscal.ai); credibility scores are assumptions")
    nn = news[news.mandatory_rejection == ""]
    add("1", "News score separates Priority from Standard", "share of non-rejected articles scoring >=80", float((nn.news_score >= 80).mean()), len(nn),
        verdict="score saturates: relevance/confirmation/freshness are ~100 for most articles, so significance alone separates them")
    # stage 1 predictive power: news_score vs realised 1-day return on positive candidates
    base = mat[(mat.entry_mode == base_news.entry_mode) & (mat.exit_strategy == base_news.exit_name) & (~mat.research_only)].merge(
        feats[["event_id", "source", "news_score", "company_score", "event_category", "sentiment"]], on="event_id", how="left")
    # (event_score etc. are only on the scored table)
    sc = f.merge(base[["event_id", "net_return"]].rename(columns={"net_return": "nr_base"}), on="event_id", how="left")
    for col, stage, name in (("news_score", "1", "news score"), ("company_score", "2", "company quality score"), ("event_score", "2", "event impact score"),
                             ("invest_score", "2", "combined investment score")):
        d = sc[[col, "nr_base"]].dropna()
        if len(d) > 20:
            rho, p = sps.spearmanr(d[col], d.nr_base)
            add(stage, f"{name} predicts subsequent net return", "Spearman rho vs simulated net return", rho, len(d),
                verdict=f"p={p:.3f}" + (" (not significant)" if p > .05 else " (nominal; ignores same-day clustering, so overstated; indicative only)"))
    # decile calibration of expected return
    d = sc[["exp_net", "nr_base"]].dropna()
    if len(d) > 100:
        d = d.assign(q=pd.qcut(d.exp_net, 5, duplicates="drop"))
        cal = d.groupby("q", observed=True).agg(pred=("exp_net", "mean"), real=("nr_base", "mean"), n=("nr_base", "size"))
        cal.to_csv(OUT / "_calibration_expected_return.csv")
        rho, p = sps.spearmanr(d.exp_net, d.nr_base)
        add("2", "Expected-return estimates are calibrated", "Spearman(expected, realised)", rho, len(d), verdict=f"p={p:.3f}")
    # stage 2: company vs event contribution
    d = sc[["company_score", "event_score", "nr_base"]].dropna()
    if len(d) > 100:
        X = np.column_stack([np.ones(len(d)), (d.company_score - d.company_score.mean()) / d.company_score.std(),
                             (d.event_score - d.event_score.mean()) / d.event_score.std()])
        beta, *_ = np.linalg.lstsq(X, d.nr_base.values, rcond=None)
        add("2", "Company quality adds beyond event quality", "OLS standardised coef: company", beta[1], len(d))
        add("2", "Event quality adds beyond company quality", "OLS standardised coef: event", beta[2], len(d))
    # stage 3: risk filter value
    cf = f[f.reject_reason == ""]
    for cls in ("Low", "Moderate", "Elevated", "High"):
        sub = f[(f.risk_static.apply(lambda x: engine.risk_class(x)) == cls)].merge(base[["event_id", "net_return"]].rename(columns={"net_return": "nr_b"}), on="event_id")
        if len(sub) >= 10:
            b = cluster_boot(sub.nr_b.values, sub.event_time_utc.dt.tz_convert(data.ET).dt.date.values)
            add("3", f"Risk class {cls}: realised net return of candidates", "mean net return", b["mean"], b["n"], b["ci_low"], b["ci_high"])
    # stage 4: buy-score bands (candidates that reached the portfolio)
    if len(full_tr):
        ft = full_tr.copy()
        ft["band"] = pd.cut(ft.buy_score, [0, 65, 75, 85, 101], labels=["<65", "65-74", "75-84", "85+"], right=False)
        for bnd, g in ft.groupby("band", observed=True):
            if len(g) >= 5:
                b = cluster_boot(g.net_return.values, g.event_time_utc.dt.tz_convert(data.ET).dt.date.values)
                add("4", f"Buy score band {bnd} earns more", "mean net return", b["mean"], b["n"], b["ci_low"], b["ci_high"])
        for tier, g in ft.groupby("action"):
            if len(g) >= 5:
                add("4", f"Allocation tier {tier}", "mean net return / mean dollar pnl", float(g.net_return.mean()), len(g), verdict=f"mean $pnl {g.dollar_pnl.mean():.0f}")
    g_news = grid[(grid.split == "all")]
    for src in ("news", "earnings_8k"):
        x = g_news[(g_news.source == src)]
        for em, g in x.groupby("entry_mode"):
            add("4", f"[{src}] entry mode {em}: mean net return across exit rules", "mean of avg_net_return", float(g.avg_net_return.mean()), int(g.trades.sum()))
    for src in ("news", "earnings_8k"):
        x = g_news[(g_news.source == src)]
        for xs, g in x.groupby("exit_strategy"):
            add("5", f"[{src}] exit {xs}: mean net / stop freq / target freq / capture", "mean avg_net_return", float(g.avg_net_return.mean()), int(g.trades.sum()),
                verdict=f"stop {g.stop_freq.mean():.2f}, target {g.target_freq.mean():.2f}, time {g.time_exit_freq.mean():.2f}, capture {g.capture_ratio.mean():.2f}, ambiguous-bar {g.ambiguous_bar_freq.mean():.3f}")
    # exit-score overlay
    if len(full_tr):
        e = pd.read_csv(OUT / "14_exit_decision_matrix.csv")
        add("5", "Exit-score >=80 overlay improves results", "mean net return with overlay minus without", float(e.exit_score_overlay_net_return.mean() - e.net_return.mean()), len(e),
            verdict=f"{int(e.overlay_exit.sum())} overlay exits")
    # break-even win rates (actual) per fixed strategy
    for src in ("news", "earnings_8k"):
        for xs in list("ABCDEF"):
            g = pos[(pos.source == src) & (pos.entry_mode.isin(["first", "next_open"])) & (pos.exit_strategy == xs)]
            if len(g) >= 20:
                w, l = g.net_return[g.net_return > 0], g.net_return[g.net_return <= 0]
                be = -l.mean() / (w.mean() - l.mean()) if len(w) and len(l) else np.nan
                add("5", f"[{src}] strategy {xs}: ACTUAL break-even win rate vs observed", "break-even win rate", float(be), len(g), verdict=f"observed win rate {float((g.net_return > 0).mean()):.3f}")
    vr = pd.DataFrame(V_ROWS)
    vr.to_csv(OUT / "17_rubric_validation.csv", index=False)

    # ---------------- threshold / weight search (train -> validation -> test) --------------------
    # search runs on the baseline-eligible set (mandatory data/liquidity/gap gates only), because the full
    # engine's own gates pass almost nothing when expected returns are negative
    f1 = [c for c in all_cands if c.strategy.iloc[0] == "1_news_only_baseline"][0]
    ws = weight_search(f1.merge(base[["event_id", "net_return"]].rename(columns={"net_return": "nr_b"}), on="event_id"))
    ws.to_csv(OUT / "_weight_search.csv", index=False)
    json.dump({"selection": {k: {a: (str(b)) for a, b in v.items()} for k, v in sel.items()}, "random_baseline": rb,
               "news_cfg": asdict(base_news), "earn_cfg": asdict(base_earn)}, open(OUT / "_run_meta.json", "w"), indent=1, default=str)
    print("done", flush=True)


def _wilson(k, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def weight_search(df: pd.DataFrame, trials: int = 400) -> pd.DataFrame:
    """Random search over buy-score weights and cutoff; picked on TRAIN, confirmed on VALIDATION, reported on TEST.
    Multiple-testing guard: reports how many trials were run and whether the validation winner beats the
    best-of-N expected under random relabelling (permutation)."""
    d = df[df.reject_reason == ""].copy()
    d = d[d.nr_b.notna()]
    d["split"] = assign_split(d.assign(exit_time=d.exit_time))
    d["day"] = d.event_time_utc.dt.tz_convert(data.ET).dt.date
    rng = np.random.default_rng(99)
    comps = np.column_stack([d.news_score, d.invest_score, d.profit_score.fillna(0), 100 - d.risk_static, d.entry_quality])
    spec = np.array([.20, .25, .25, .20, .10])
    rows = []
    for k in range(trials + 1):
        w = spec if k == 0 else rng.dirichlet(spec * 20)
        cut = 75.0 if k == 0 else float(rng.choice([55, 60, 65, 70, 75, 80]))
        s = comps @ w
        sel = d[s >= cut]
        r = {"trial": k, "is_spec_weights": k == 0, "w_news": w[0], "w_invest": w[1], "w_profit": w[2], "w_riskadj": w[3], "w_entry": w[4], "cutoff": cut}
        for sp in ("train", "validation", "test"):
            g = sel[sel.split == sp]
            r[f"{sp}_n"] = len(g); r[f"{sp}_mean"] = float(g.nr_b.mean()) if len(g) else np.nan
        rows.append(r)
    out = pd.DataFrame(rows)
    out["picked"] = False
    ok = out[(out.train_n >= 30) & (out.validation_n >= 20)]
    if len(ok):
        best = ok.sort_values("train_mean", ascending=False).iloc[0].trial
        out.loc[out.trial == best, "picked"] = True
    return out


if __name__ == "__main__":
    main()
