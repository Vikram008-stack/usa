"""Builds: 20_data_availability_report.csv, 21_data_dictionary.csv, rubrics workbook, PDF summary, markdown reports, ZIP.

Run: python -m anchorline.build_reports   (after run_all)
"""
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .common import OUT, RAW, ROOT

REP = ROOT / "reports"
REP.mkdir(exist_ok=True)
pct = lambda x: "n/a" if x is None or not np.isfinite(x) else f"{x*100:.2f}%"


# ------------------------------------------------------------------------------------------ rubrics
def rubric_tables() -> dict:
    T = {}
    T["S1_news_rubric"] = pd.DataFrame({"parameter": ["Source credibility", "Financial significance", "Company-specific relevance", "Event confirmation", "News freshness"],
                                        "weight": [.25, .25, .20, .15, .15],
                                        "implementation": ["publisher/wording heuristic: official company announcement 95, aggregator-republished 60, rumor 0 (single publisher in data)",
                                                           "base score by subcategory + deal value / trailing annual revenue (1/3/5/10% bands)",
                                                           "company alias in headline 100, in text 60, absent 15 (also rejects wrong ticker)",
                                                           "official verb 100, neutral 70, hedged 55, rumor 15",
                                                           "100 at publication; entry-delay modes test decay empirically"]})
    T["S1_source_credibility"] = pd.DataFrame({"source": ["SEC filing / official regulatory release", "Official company announcement", "Established financial news agency",
                                                          "Established financial publication", "Unverified secondary publication", "Unverified social media / rumor"],
                                               "initial_score": [100, 95, 85, 75, 40, 0]})
    T["S1_news_decision"] = pd.DataFrame({"news_score": ["80-100", "65-79", "50-64", "<50"], "decision": ["Priority investment analysis", "Standard investment analysis", "Wait for additional confirmation", "Reject"]})
    T["S1_mandatory_rejections"] = pd.DataFrame({"rule": ["Duplicate event", "Unverified rumor", "Incorrect ticker mapping", "Missing original publication timestamp", "Material information unavailable", "Invalidated by subsequent announcement"],
                                                  "implemented": ["yes (72h, token Jaccard>=0.6)", "yes (keyword rule)", "yes (alias check)", "yes", "partly (missing market data rejects at Stage 3)", "yes (keyword + overlap rule)"]})
    T["S2_company_rubric"] = pd.DataFrame({"parameter": ["Revenue growth", "Earnings growth", "Operating profitability", "Cash-flow generation", "Debt and financial stability", "Valuation vs peers", "Sector and competitive strength"],
                                           "weight": [.15, .15, .15, .15, .15, .10, .15],
                                           "implementation": ["YoY (quarterly else annual), sector percentile", "diluted EPS YoY, sector percentile", "operating margin (net margin for banks/REITs)", "(OCF-capex)/revenue (ROE for banks/REITs)",
                                                              "LT debt/equity (equity ratio for banks/REITs); distressed flag caps score at 55", "P/E sector percentile; negative EPS = worst", "sector ETF 60d rank + stock 120d rank in sector"]})
    T["S2_event_rubric"] = pd.DataFrame({"parameter": ["Financial impact of news", "Surprise vs expectations", "Historical performance of similar events", "Persistence of impact", "Supporting market conditions"],
                                         "weight": [.30, .25, .25, .10, .10],
                                         "implementation": ["significance score / EPS-surprise size", "EPS surprise (earnings only; unobservable for general news -> weight re-normalised)", "expanding window of PRIOR realised outcomes, min sample 30, shrunk to source mean",
                                                            "category prior", "100 - market risk component"]})
    T["S2_matrix"] = pd.DataFrame({"company": ["High", "High", "High", "Medium", "Medium", "Medium", "Low", "Low", "Low"], "event": ["High", "Medium", "Low"] * 3,
                                   "decision": ["Priority candidate", "Standard candidate", "Reject", "Candidate with additional checks", "Wait", "Reject", "High-risk research category", "Reject", "Reject"]})
    T["S3_risk_rubric"] = pd.DataFrame({"parameter": ["Stock volatility", "Liquidity and spread", "Company-specific risk", "Market and sector risk", "Portfolio concentration", "Execution and operational risk"],
                                        "weight": [.20, .15, .20, .15, .20, .10],
                                        "implementation": ["ATR% 1%->0, 5%->100", "20d dollar volume $500M->0, $10M->100 (spread = ASSUMED tier, no quotes downloaded)", "distressed 60, negative OCF 20, +20 per negative news in 5d",
                                                           "VIX 15->0/35->100, SPY 5d drop, SPY 60d drawdown", "0 until half of any exposure limit is used, 100 at the limit (computed live in the portfolio)", "fixed 10 in backtest (no live feed)"]})
    T["S3_risk_matrix"] = pd.DataFrame({"risk_score": ["0-25", "26-45", "46-60", ">60"], "class": ["Low", "Moderate", "Elevated", "High"], "action": ["Normal allocation", "Reduced allocation", "Wait or reject", "Reject"]})
    T["S3_safety_rules"] = pd.DataFrame({"rule": ["Max single stock", "Max sector", "Max risk per trade", "Max aggregate planned risk", "Max daily loss", "Max pilot drawdown", "Max positions", "Min ADV", "Max spread", "Min price"],
                                         "limit": ["10%", "25%", "0.2%", "1%", "2%", "5%", "10", "$10M", "0.5%", "$5"],
                                         "enforced_in_backtest": ["yes", "yes", "yes (sizing)", "yes", "yes (blocks new trades)", "yes (kill switch)", "yes", "yes", "assumed-spread only (no quotes)", "yes"]})
    T["S4_buy_rubric"] = pd.DataFrame({"parameter": ["News quality", "Investment quality", "Historical expected profitability", "Risk-adjusted opportunity", "Entry execution quality"], "weight": [.20, .25, .25, .20, .10]})
    T["S4_buy_matrix"] = pd.DataFrame({"buy_score": ["85-100", "85-100", "75-84", "75-84", "65-74", "<65", "any"], "risk": ["Low", "Moderate", "Low", "Moderate", "Low/Moderate", "any", "High"],
                                       "action": ["Full (10%)", "Reduced (5%)", "Standard (7.5%)", "Reduced (5%)", "Wait", "Reject", "Reject"]})
    T["S4_sizing"] = pd.DataFrame({"tier": ["Full", "Standard", "Reduced", "Limited", "Rejected"], "allocation": [.10, .075, .05, .025, 0], "amount_on_100k": [10000, 7500, 5000, 2500, 0],
                                   "actual_size": ["minimum of: tier ceiling, cash, single-stock capacity, sector capacity, risk budget (0.2% equity / stop loss incl. costs), 1% of ADV$, aggregate planned risk"] * 5})
    T["S5_exit_rubric"] = pd.DataFrame({"parameter": ["Thesis deterioration", "Adverse price movement", "Negative follow-up news", "Remaining upside deterioration", "Market and portfolio risk"], "weight": [.30, .25, .20, .15, .10]})
    T["S5_exit_matrix"] = pd.DataFrame({"condition": ["Stop-loss", "Profit target (fixed-target strategy)", "Thesis invalidated", "3-day limit", "Exit score >=80", "Exit score 60-79", "Exit score 40-59", "Exit score <40", "Severe portfolio breach"],
                                        "action": ["Sell", "Sell", "Sell", "Sell", "Sell", "Reassess / test reduced exposure", "Hold, monitor", "Hold", "Controlled liquidation"]})
    return T


# ------------------------------------------------------------------------------------------ availability
def availability() -> pd.DataFrame:
    news = pd.read_parquet(OUT / "04_historical_news.parquet", columns=["published_at_utc", "publisher"])
    av = pd.read_csv(OUT / "07_earnings_expectations.csv")
    fund = pd.read_parquet(OUT / "06_company_fundamentals.parquet", columns=["symbol", "metric"])
    uni = pd.read_csv(OUT / "01_stock_universe.csv")
    d = pd.read_parquet(OUT / "02_historical_daily_prices.parquet", columns=["timestamp"])
    rows = [
        ["Stock universe", "100 liquid US stocks across 11 sectors", "analyst-curated list", "PARTIAL", f"{(uni.type=='stock').sum()} stocks + {(uni.type!='stock').sum()} ETFs", "98 not 100; current large caps (survivorship bias); no point-in-time index constituents"],
        ["Daily prices", "3+ years before pilot", "Alpaca SIP", "AVAILABLE", f"{str(d.timestamp.min())[:10]} to {str(d.timestamp.max())[:10]}", "adjusted + raw close; SIP works on this plan for history"],
        ["Minute prices", "minute OHLCV", "Alpaca SIP", "PARTIAL", "2026-04-01 to 2026-12-07 (stocks+ETFs)", "only the news window; earnings events before 2026 are simulated on daily bars"],
        ["Bid/ask quotes", "historical quotes", "Alpaca", "NOT DOWNLOADED", "probe confirmed access; not bulk-downloaded", "spreads are ASSUMED by dollar-volume tier (2-8 bps/side); Stage 3 spread rule untestable"],
        ["Trades / halts", "trades, halts", "Alpaca", "NOT DOWNLOADED", "-", "halt rule not backtested"],
        ["News", "3+ years, all categories", "Alpaca News", "PARTIAL", f"{news.published_at_utc.min()[:10]} to {news.published_at_utc.max()[:10]}; {len(news)} articles; {news.publisher.nunique()} publisher(s)", "history starts 2026-04-29 on this account; single publisher; timestamps quantised to :01/:31 batches"],
        ["Financial statements", "point-in-time fundamentals", "SEC EDGAR XBRL", "AVAILABLE", f"{len(fund)} facts, {fund.symbol.nunique()} symbols", "each fact carries its filing date; Q4 derived values not reconstructed; market cap/valuation approximated with price / annual EPS"],
        ["Earnings release timestamps", "event times", "SEC EDGAR 8-K Item 2.02", "AVAILABLE", "2021 onwards, accepted timestamps", "-"],
        ["Analyst EPS expectations", "actual vs expected", "Alpha Vantage (free)", "PARTIAL", f"{av.symbol.nunique()} of 98 symbols (25 calls/day)", "rerun daily to complete; estimates are not point-in-time snapshots"],
        ["Analyst revenue expectations", "consensus revenue", "none free", "UNAVAILABLE", "-", "revenue-surprise subcase not backtestable"],
        ["Management guidance history", "guidance / revisions", "none free (filings text)", "UNAVAILABLE", "-", "guidance subcase only via headline keywords (raises/lowers)"],
        ["Macro: rates, VIX, inflation, jobs, GDP", "economic data", "FRED / ALFRED", "AVAILABLE", "2020 onwards; revised series carry vintage dates", "BLS/BEA/Fed not queried separately (FRED mirrors them)"],
        ["Corporate actions", "splits/dividends", "Alpaca adjusted bars", "PARTIAL", "reflected in adjusted prices", "no separate corporate-action table downloaded"],
        ["Market beta, sector correlation, ATR, gaps", "risk metrics", "derived from daily bars", "AVAILABLE", "rolling windows", "-"],
        ["Execution prices / slippage", "historical execution", "none", "UNAVAILABLE", "-", "slippage modelled (tiered half-spread; stops pay 2x); no real fills exist"],
    ]
    return pd.DataFrame(rows, columns=["dataset", "required", "source", "status", "coverage", "limitations_and_notes"])


DICT = {
    "symbol": ("Ticker", "text", "Alpaca/universe"), "sector": ("GICS-style sector assigned in universe file", "text", "curated"),
    "timestamp": ("Bar start time", "UTC", "Alpaca"), "open": ("Open price (adjusted for daily file; raw for minute)", "USD", "Alpaca"),
    "high": ("High", "USD", "Alpaca"), "low": ("Low", "USD", "Alpaca"), "close": ("Close", "USD", "Alpaca"), "volume": ("Share volume", "shares", "Alpaca"),
    "trade_count": ("Trades in bar", "count", "Alpaca"), "vwap": ("Volume-weighted average price", "USD", "Alpaca"), "close_raw": ("Unadjusted close", "USD", "Alpaca"),
    "volume_raw": ("Unadjusted volume", "shares", "Alpaca"),
    "news_article_id": ("Alpaca article id", "id", "Alpaca News"), "headline": ("Headline", "text", "Alpaca News"), "publisher": ("Publisher (source field)", "text", "Alpaca News"),
    "published_at_utc": ("ORIGINAL publication time, preserved", "UTC", "Alpaca News"), "updated_at_utc": ("Last update time", "UTC", "Alpaca News"),
    "source_url": ("Article URL", "url", "Alpaca News"), "event_category": ("A financial results, B deals, C product/tech, D regulatory/legal, E macro, Other = outside five categories", "code", "classifier"),
    "event_subcategory": ("Rule-based subcategory", "text", "classifier"), "sentiment": ("positive/neutral/negative/mixed (rule-based, ~79% audited accuracy)", "text", "classifier"),
    "score_credibility": ("0-100 source credibility (assumption-based)", "score", "classifier"), "score_significance": ("0-100 financial significance", "score", "classifier"),
    "score_relevance": ("0-100 company-specific relevance", "score", "classifier"), "score_confirmation": ("0-100 event confirmation", "score", "classifier"),
    "score_freshness": ("0-100 freshness at publication", "score", "classifier"), "news_score": ("Weighted news score 0-100 (25/25/20/15/15)", "score", "classifier"),
    "deal_value_usd": ("Dollar amount parsed from text", "USD", "classifier"), "deal_to_revenue_ratio": ("Deal value / latest annual revenue known at publication", "ratio", "classifier+EDGAR"),
    "duplicate_event_id": ("Id of first article describing the same event", "id", "classifier"), "mandatory_rejection": ("Semicolon list of mandatory rejection reasons; empty = none", "text", "classifier"),
    "news_decision": ("Decision band from news score", "text", "classifier"),
    "metric": ("Standardised fundamental metric", "text", "EDGAR"), "xbrl_tag": ("Source XBRL tag", "text", "EDGAR"), "period_start": ("Fact period start", "date", "EDGAR"), "period_end": ("Fact period end", "date", "EDGAR"),
    "filed": ("Date the fact became public (point-in-time key)", "date", "EDGAR"), "form": ("SEC form", "text", "EDGAR"), "value": ("Fact value", "see unit", "EDGAR / FRED"), "unit": ("Unit of value", "text", "EDGAR"),
    "accession": ("SEC accession number", "id", "EDGAR"), "reportedEPS": ("Reported EPS", "USD/share", "Alpha Vantage"), "estimatedEPS": ("Consensus EPS estimate", "USD/share", "Alpha Vantage"),
    "surprise": ("reported - estimated", "USD/share", "Alpha Vantage"), "surprisePercentage": ("Provider surprise %", "percent", "Alpha Vantage"),
    "series_id": ("FRED series id", "text", "FRED"), "realtime_start": ("Date this value was first published (ALFRED vintage)", "date", "ALFRED"),
    "atr_pct": ("14-day ATR / close", "fraction", "derived"), "adv_usd": ("20-day average dollar volume", "USD", "derived"), "beta60": ("60-day beta vs SPY", "ratio", "derived"),
    "gap_freq60": ("Share of last 60 days with open gap >2%", "fraction", "derived"), "vix": ("VIX close, last close before event", "index", "FRED"), "spy_ret5": ("SPY 5-day return", "fraction", "derived"),
    "risk_volatility": ("Risk component 0-100", "score", "engine"), "risk_liquidity": ("Risk component 0-100", "score", "engine"), "risk_company": ("Risk component 0-100", "score", "engine"),
    "risk_market": ("Risk component 0-100", "score", "engine"), "risk_static": ("Weighted risk excluding portfolio-concentration term", "score", "engine"),
    "company_score": ("Company quality 0-100 (sector-percentile, point-in-time)", "score", "engine"), "event_score": ("Event quality 0-100", "score", "engine"),
    "company_band": ("High>=80, Medium 60-79, Low<60", "text", "engine"), "event_band": ("Same bands", "text", "engine"), "stage2_decision": ("Investment decision matrix result", "text", "engine"),
    "hist_n": ("Number of prior similar events with completed outcomes", "count", "engine"), "exp_net": ("Expected net return after costs (shrunk, prior outcomes only)", "fraction", "engine"),
    "exp_ret_1d": ("Mean prior 1-day return from entry", "fraction", "engine"), "exp_ret_2d": ("Mean prior 2-day return", "fraction", "engine"), "exp_ret_3d": ("Mean prior 3-day return", "fraction", "engine"),
    "p_loss": ("Share of similar prior trades with net<0", "fraction", "engine"), "p_target": ("Share reaching target", "fraction", "engine"), "p_stop": ("Share stopped out", "fraction", "engine"), "p_time": ("Share exiting on time limit", "fraction", "engine"),
    "avg_mfe": ("Mean maximum favorable excursion", "fraction", "engine"), "avg_mae": ("Mean maximum adverse excursion", "fraction", "engine"), "median_hold_days": ("Median holding days", "days", "engine"),
    "entry_mode": ("first, 5m, 15m, 30m, 60m, next_open, stabilize", "text", "simulator"), "exit_strategy": ("A-F fixed target/stop, ATR, TRAIL, PARTIAL, TIME3", "text", "simulator"),
    "entry_time": ("Simulated entry time", "UTC", "simulator"), "exit_time": ("Simulated exit time", "UTC", "simulator"), "entry_price": ("Entry fill incl. half-spread slippage", "USD", "simulator"),
    "entry_open": ("Entry bar open before slippage", "USD", "simulator"), "gross_return": ("Return before costs", "fraction", "simulator"), "slippage_cost": ("Round-trip modelled cost", "fraction", "simulator"),
    "net_return": ("Return after modelled costs", "fraction", "simulator"), "exit_reason": ("target/stop/stop_gap/trail/time", "text", "simulator"), "ambiguous_bar": ("Stop and target in same bar (stop assumed first)", "bool", "simulator"),
    "mfe": ("Maximum favorable excursion", "fraction", "simulator"), "mae": ("Maximum adverse excursion", "fraction", "simulator"), "hold_days": ("Calendar days held", "days", "simulator"),
    "stop_pct": ("Stop distance", "fraction", "simulator"), "target_pct": ("Target distance", "fraction", "simulator"), "ret_day1": ("Close of day 1 vs entry", "fraction", "simulator"),
    "ret_day2": ("Close of day 2 vs entry", "fraction", "simulator"), "ret_day3": ("Close of day 3 vs entry", "fraction", "simulator"), "source": ("Bars used: minute or daily / event source", "text", "simulator"),
    "shares": ("Whole shares", "shares", "portfolio"), "position_usd": ("Position size", "USD", "portfolio"), "pct_of_equity": ("Position / equity", "fraction", "portfolio"), "dollar_pnl": ("Dollar P&L", "USD", "portfolio"),
    "action": ("Allocation tier", "text", "engine"), "buy_score": ("Buy score 0-100", "score", "engine"), "risk_score": ("Total risk score incl. concentration", "score", "engine"), "risk_class": ("Low/Moderate/Elevated/High", "text", "engine"),
    "sizing_binding": ("Which sizing limit set the position", "text", "portfolio"), "reject_reason": ("Why a candidate was not traded", "text", "engine"), "reason": ("Rejection reason", "text", "engine"),
    "strategy": ("Strategy variant", "text", "run_all"), "equity": ("Realised-equity after exits that day (no mark-to-market)", "USD", "portfolio"), "date": ("Date", "date", "-"),
}


def data_dictionary():
    rows = []
    for f in sorted(OUT.glob("[0-2][0-9]_*")):
        if f.suffix == ".parquet":
            cols = pd.read_parquet(f).columns
        elif f.name.endswith(".csv.gz") or f.suffix == ".csv":
            cols = pd.read_csv(f, nrows=3).columns
        else:
            continue
        for c in cols:
            cc = c[6:] if c.startswith("limit_") else c
            d = DICT.get(c) or DICT.get(cc) or ((f"Sizing limit '{cc}' in USD at decision time", "USD", "portfolio") if c.startswith("limit_") else
                                                (f"Component score for {c.replace('cq_', '')} (sector percentile 0-100)", "score", "engine") if c.startswith("cq_") else
                                                (f"Event-impact sub-score {c}", "score", "engine") if c.startswith("ev_") else
                                                ("Derived field; see backtest_methodology.md", "", "pipeline"))
            rows.append({"file": f.name, "field": c, "definition": d[0], "unit": d[1], "source": d[2]})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------------ main
def main():
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    avail = availability(); avail.to_csv(OUT / "20_data_availability_report.csv", index=False)
    dd = data_dictionary(); dd.to_csv(OUT / "21_data_dictionary.csv", index=False)
    comp = pd.read_csv(OUT / "16_strategy_comparison.csv")
    grid = pd.read_csv(OUT / "_entry_exit_grid.csv")
    val = pd.read_csv(OUT / "17_rubric_validation.csv")
    split = pd.read_csv(OUT / "_split_performance.csv")
    sig = pd.read_csv(OUT / "_sentiment_signal.csv")
    ws = pd.read_csv(OUT / "_weight_search.csv")
    meta = json.load(open(OUT / "_run_meta.json"))
    cand = pd.read_parquet(OUT / "_all_candidates_scored.parquet", columns=["strategy", "reject_reason", "source"])
    news = pd.read_parquet(OUT / "05_classified_news.parquet", columns=["event_category", "mandatory_rejection"])

    # Excel workbook
    T = rubric_tables()
    with pd.ExcelWriter(REP / "Anchorline_rubrics_and_matrices.xlsx", engine="openpyxl") as xw:
        pd.DataFrame({"sheet": list(T) + ["R_strategy_comparison", "R_entry_exit_grid", "R_rubric_validation", "R_data_availability"],
                      "note": ["Initial hypotheses from the brief; see R_ sheets for what the data supports"] * (len(T) + 4)}).to_excel(xw, sheet_name="README", index=False)
        for k, v in T.items():
            v.to_excel(xw, sheet_name=k[:31], index=False)
        comp.to_excel(xw, sheet_name="R_strategy_comparison", index=False)
        grid[grid.split == "all"].to_excel(xw, sheet_name="R_entry_exit_grid", index=False)
        val.to_excel(xw, sheet_name="R_rubric_validation", index=False)
        avail.to_excel(xw, sheet_name="R_data_availability", index=False)

    # key numbers
    full = comp[comp.strategy == "4_complete_five_stage"].iloc[0]
    base = comp[comp.strategy == "1_news_only_baseline"].iloc[0]
    n_full = int(0 if pd.isna(full.trades) else full.trades)
    g_all = grid[grid.split == "all"]
    best = g_all.sort_values("avg_net_return", ascending=False).head(5)[["source", "entry_mode", "exit_strategy", "trades", "avg_net_return", "ci_low", "ci_high"]]
    any_sig = bool(((g_all.ci_low > 0)).any())
    reject_counts = cand[(cand.strategy == "4_complete_five_stage")].reject_reason.str.replace(r"\(.*\)", "", regex=True).replace("", "passed gates").value_counts()
    sel = meta["selection"]
    pos_sent = sig[(sig.cut.str.startswith("sentiment")) & (sig.group.isin(["positive", "negative"]))]
    pk = ws[ws.picked]
    spec = ws[ws.is_spec_weights].iloc[0]
    n_elig = int(((ws.train_n >= 30) & (ws.validation_n >= 20)).sum())
    wsum = (f"Weight/threshold search ({len(ws)-1} random trials + spec weights): the spec weights at cutoff 75 select {int(spec.train_n)} trades "
            f"(buy scores rarely reach 75 because expected-return scores are low). The train-best trial ({n_elig} eligible) earned {pct(pk.train_mean.iloc[0])} on train and "
            f"{pct(pk.validation_mean.iloc[0])} on validation, so it did not generalise; its test result ({pct(pk.test_mean.iloc[0])}, n={int(pk.test_n.iloc[0])}) is not treated as validated."
            if len(pk) else "Weight/threshold search found no eligible trial.")

    def md_table(df):
        return df.to_markdown(index=False) if hasattr(df, "to_markdown") else df.to_string(index=False)
    try:
        import tabulate  # noqa
    except Exception:
        md_table = lambda df: "```\n" + df.round(4).to_string(index=False) + "\n```"

    summary_points = [
        f"The complete five-stage engine placed **{n_full} trades** in the historical backtest. Its own safety rules (positive expected net return after costs, adequate evidence) rejected almost everything because no event type showed positive expected net return.",
        f"News-only baseline: {int(base.trades)} trades, mean net {pct(base.avg_net_return)} per trade (95% day-clustered CI {pct(base.ci_low)} to {pct(base.ci_high)}), win rate {pct(base.win_rate)}. Market-adjusted mean {pct(base.market_adj_mean)}.",
        f"Of {len(g_all)} (source x entry x exit) combinations, {'some have' if any_sig else 'none has'} a 95% confidence interval entirely above zero; the entry/exit selection (train -> validation, Holm-corrected) chose: news = {sel['news']['selected_on_train_confirmed_on_validation']}, earnings = {sel['earnings_8k']['selected_on_train_confirmed_on_validation']}.",
        "Sentiment shows no gross edge: "
        + "; ".join(f"{r.source} {r.group}: gross {pct(r.mean_gross)} (n={int(r.n)})" for r in pos_sent.itertuples()) + ".",
        "No subgroup of positive news (category x subcategory) survived Holm correction.",
        wsum,
        "Stage-1 classifier audit (80 articles, single rater): category accuracy 73.8%, sentiment accuracy 78.8%. The news score saturates (38% of valid articles score >=80).",
        "News history on this account starts 2026-04-29 (~7 months, one publisher). Earnings events cover 2021-2026 for the symbols with Alpha Vantage data. Results are therefore underpowered; they are evidence of NO demonstrated edge, not proof of no edge.",
    ]
    rec = f"""# Recommended pilot configuration (Dec 14-18, 2026)

**Verdict: no configuration is statistically supported as profitable.** The evidence does not justify expecting profit.

## What the evidence supports
- The full engine as specified places {n_full} trades historically. Forcing 20+ trades would require disabling the positive-expected-return gate, which would be a rule the data does not support. Per the brief, safety rules override volume targets.
- Costs (modelled half-spread, tiered 2-8 bps/side, stops 2x) are small relative to the lack of gross edge.

## If a pilot is run anyway (operational test, not a profitability test)
- Paper trading only; all safety limits unchanged (10% stock, 25% sector, 0.2% risk/trade, 1% aggregate risk, 2% daily loss, 5% drawdown kill switch, 10 positions, $10M ADV, $5 price).
- Use the LIMITED tier ($2,500) or smaller so the test exercises order, reconciliation and exit plumbing at negligible risk.
- Entry/exit: {meta['news_cfg']['entry_mode']} / {meta['news_cfg']['exit_name']} (defaults; the grid selected nothing). Treat the week as a data-collection exercise to extend the sample.
- Expect fewer than 20 trades. Do not relax gates to reach 20.

## What would change this recommendation
1. Longer news history (paid/other provider) to reach several hundred events per category.
2. Real historical quotes for spread/slippage (currently assumed).
3. Revenue/guidance consensus (not available free) to test Category A fully.
4. Re-running after Alpha Vantage fills all 98 symbols (about 3 more daily quotas).
"""
    (REP / "recommended_pilot_configuration.md").write_text(rec, encoding="utf-8")

    dq = f"""# Data quality report ({ts})

{md_table(avail)}

## Integrity measures implemented
- Pagination, rate-limit backoff, transient-error retry, per-symbol caching, resumable downloads, de-duplication by article id / symbol-timestamp.
- Original publication timestamps preserved (`published_at_utc`); updated time stored separately.
- Missing values stay NaN (Alpha Vantage 'None' -> NaN, FRED '.' -> NaN); never zero-filled.
- Fundamentals are point-in-time via the SEC `filed` date; macro revisions via ALFRED vintages (`realtime_start`).
- Prices adjusted consistently (Alpaca `adjustment=all`) with raw close kept for liquidity filters; entry-quality comparisons use the same basis.
- No data was fabricated; unavailable fields are listed above.

## Known data problems
- News timestamps cluster at :01 and :31 minutes (aggregator batch ingestion): the true event time may be earlier, so 'first executable price' may be later than the market-moving moment.
- One publisher only (fiscal.ai) -> credibility scores are assumptions.
- Universe is today's large caps (survivorship bias favors results, yet no edge was found).
- Alpha Vantage free tier covers part of the universe today; EPS estimates are not point-in-time snapshots.
- Stage-1 audit: category 73.8%, sentiment 78.8% accurate on 80 articles (single rater).
"""
    (REP / "data_quality_report.md").write_text(dq, encoding="utf-8")

    meth = f"""# Backtesting methodology

## Events
- News events: 24,824 articles -> rule-based classification (`anchorline/classify.py`) -> 3,452 candidate events (A-D, not rejected, score>=50, no contradictory negative news in 24h, one per symbol per day).
- Earnings events: EDGAR 8-K Item 2.02 acceptance timestamps joined to Alpha Vantage EPS actual/estimate (surprise = (actual-estimate)/max(|estimate|, 0.10)).
- Long only. Negative/neutral events are simulated only in research mode.

## Simulation (`anchorline/sim.py`)
- Entry: open of first executable regular-session bar at/after decision time (+5s latency), plus half-spread. Modes: first, +5/15/30/60 min, next open, price-stabilisation. News after-hours -> next open. Minute bars for 2026 news events; daily bars (entry at next open) for earlier earnings events.
- Exits: A-F fixed target/stop, ATR-based, trailing, partial profit, fixed 3-day. Gaps: stop fills at open if gapped; target fills at the better of target/open. Stop and target in the same bar -> stop assumed first and flagged.
- Max hold: close of third trading day. Costs: commission 0; half-spread tier by 20-day dollar volume (ASSUMED; no quotes), stop exits pay 2x.

## Decision engine (`anchorline/engine.py`, `decide.py`)
- Company quality: sector-percentile ranks of point-in-time EDGAR metrics; distressed capped at 55.
- Expected return: mean net of PRIOR similar events whose trades had already exited before the event (leak-free), group fallback (subcategory -> category -> source), min 30 events, shrunk to the source mean (k=10). Non-positive or unavailable -> reject.
- Portfolio: $100,000, chronological, all mandatory limits, one position per symbol, no negative cash, kill switch at 5% drawdown, new-trade halt at 2% daily loss.
- Equity curve is realised-P&L only (no mark-to-market) - a stated simplification.

## Validation
- Chronological splits per source (earnings: <2024 / 2024 / 2025+; news: <Aug-2026 / Aug-Sep / Oct+), PURGED so no trade window crosses a boundary.
- Day-clustered bootstrap (2,000 resamples) for CIs and one-sided p-values; Holm-Bonferroni across all tested combinations.
- Selection of entry/exit on train, confirmation on validation, test reported once.
- Benchmarks: SPY-adjusted returns and a random-entry baseline ({meta['random_baseline']['random_draws']} draws): mean {pct(meta['random_baseline']['random_mean'])}, 5-95% range {pct(meta['random_baseline']['random_p5'])} to {pct(meta['random_baseline']['random_p95'])}.
- Weight search: {len(ws)-1} random buy-score weight/cutoff trials plus the spec weights; selection on train, check on validation, report test.

## Limitations
- ~7 months of news -> low power; subgroup samples are small.
- Rule-based classifier (73.8% / 78.8% audited). Spreads assumed. Exit-score overlay evaluated on daily closes only.
- The Alpha Vantage universe is partial today.
"""
    (REP / "backtest_methodology.md").write_text(meth, encoding="utf-8")

    readme = f"""# Anchorline: historical data and validation framework

**No trades were placed. The code contains no order-placing client** (only Alpaca market-data endpoints).

## Setup
1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPHAVANTAGE_API_KEY, FRED_API_KEY, SEC_USER_AGENT (name + contact email). `.env` is git-ignored and excluded from the ZIP.

## Reproduce (in order)
```
python -m anchorline.universe
python -m anchorline.prices daily
python -m anchorline.prices minute
python -m anchorline.news
python -m anchorline.edgar
python -m anchorline.macro
python -m anchorline.earnings_av      # 25 symbols/day on the free tier; rerun daily
python -m anchorline.classify
python -m anchorline.events
python -m anchorline.pipeline prep
python -m anchorline.run_all
python -m anchorline.extras
python -m anchorline.build_reports
```
## Outputs
`data/master/` holds files 01-21 (large files as parquet with CSV samples). `reports/` holds the PDF summary, rubric workbook and markdown reports. `data/master/provenance.jsonl` records source and retrieval time for each dataset.
"""
    (ROOT / "README.md").write_text(readme, encoding="utf-8")

    # PDF
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    ss = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(REP / "Anchorline_executive_summary.pdf"), pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40)
    S = [Paragraph("Anchorline: Executive Summary", ss["Title"]), Paragraph(f"Historical validation of the five-stage news-driven engine. Generated {ts}. No trades were placed.", ss["Normal"]), Spacer(1, 10)]
    S.append(Paragraph("Bottom line", ss["Heading2"]))
    S.append(Paragraph("No configuration was demonstrated to be profitable. The engine's own risk rules correctly refuse to trade when expected net return is not positive. We do not recommend relaxing them to reach the 20-trade target.", ss["Normal"]))
    S.append(Paragraph("Key findings", ss["Heading2"]))
    for p in summary_points:
        S.append(Paragraph("â€¢ " + p.replace("**", ""), ss["Normal"])); S.append(Spacer(1, 3))
    S.append(Paragraph("Strategy comparison (all periods)", ss["Heading2"]))
    rows = [["Strategy", "Trades", "Win %", "Avg net", "95% CI low", "95% CI high", "Mkt-adj avg"]]
    for r in comp.itertuples():
        rows.append([r.strategy, "0" if pd.isna(r.trades) else int(r.trades), pct(r.win_rate), pct(r.avg_net_return), pct(r.ci_low), pct(r.ci_high), pct(r.market_adj_mean)])
    t = Table(rows, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("FONTSIZE", (0, 0), (-1, -1), 8), ("GRID", (0, 0), (-1, -1), .3, colors.grey)]))
    S += [t, Spacer(1, 8), Paragraph("Data limitations", ss["Heading2"])]
    for p in ["News history starts 2026-04-29 and has a single publisher; spreads are assumed (no quotes downloaded); consensus revenue and guidance history are unavailable on free sources; the universe is current large caps (survivorship bias); Alpha Vantage covers only part of the universe until its daily quota allows completion.",
              "Interpretation: absence of evidence in a small, short sample is not proof that no edge exists, but nothing here supports trading expectations."]:
        S.append(Paragraph(p, ss["Normal"])); S.append(Spacer(1, 4))
    doc.build(S)
    print("reports built")

    # ZIP (no secrets, no logs, no raw caches)
    zpath = ROOT / "Anchorline_package.zip"
    if zpath.exists():
        zpath.unlink()
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in list(ROOT.glob("anchorline/*.py")) + [ROOT / n for n in ("downloader.py", "probe_access.py", "requirements.txt", ".env.example", ".gitignore", "README.md")]:
            if p.exists():
                z.write(p, p.relative_to(ROOT))
        for p in REP.glob("*"):
            z.write(p, p.relative_to(ROOT))
        for p in OUT.glob("*"):
            if p.name.startswith("_") and p.name not in ("_audit_stage1.csv", "_entry_exit_grid.csv", "_split_performance.csv", "_sentiment_signal.csv", "_weight_search.csv", "_run_meta.json", "_calibration_expected_return.csv"):
                continue                                   # intermediates rebuilt by the pipeline
            z.write(p, Path("data/master") / p.name)
    print("zip:", zpath, round(zpath.stat().st_size / 1e6, 1), "MB")


if __name__ == "__main__":
    main()

