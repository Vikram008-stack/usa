# ANCHORLINE: the rubrics exactly as deployed (version 1), for cross-checking against the assignment brief

Nothing here is changed yet. Where the written configuration and the running code disagree, both are shown.
Source: the active configuration (`brain` v1) plus `anchorline_app/decision.py`, `anchorline/engine.py`, `anchorline/decide.py`, `anchorline/classify.py`.

## Stage 1 - News (can this news go to investment analysis?)
**News score (0-100) = 0.25 x source credibility + 0.25 x financial significance + 0.20 x company relevance + 0.15 x event confirmation + 0.15 x freshness**

| Part | How it is rated today |
|---|---|
| Source credibility | 95 if the headline is an official-sounding company announcement naming the company (and is not an analyst note); 60 otherwise; 0 and rejected if the text contains rumour words ("reportedly", "sources say"...). The configured table (SEC filing 100, company 95, news agency 85, publication 75, secondary 40, rumour 0) is NOT used: the code only ever assigns 95, 60 or 0. |
| Financial significance | Fixed number per category and sub-type (Future guidance 75, Earnings surprise 80, Revenue surprise 70, Margin 60, M&A 60, Contract win 45, Contract cancel 55, FDA approval 75, Fine 55, Investigation 55, Lawsuit 45, Recall 60, Cyber 55, Launch 40). Category default: A 65, B 35, C 35, D 45, E 30. Deals add +10/+20/+30/+40 when the deal is 1/3/5/10% of trailing revenue. Everything outside the five categories is fixed at 10. |
| Company relevance | 100 if the company name or ticker is in the headline; 60 if only in the summary; 15 otherwise (and then rejected as "incorrect ticker mapping"). |
| Event confirmation | 15 if rumour words; 55 if hedged ("plans", "expects", "in talks", "may"); 100 if an official verb ("announces", "reports", "completes"...); 70 otherwise. |
| Freshness | Constant 100 for every article. The 15% weight does nothing today (an article 19 hours old scores the same as one a minute old). |

**Category** is set by keyword patterns (word-start matching since the 11 Dec fix) into A results, B deals, C product/technology, D regulatory/legal, E macro. Anything matching the "analyst note / schedule / conference / dividend / stake" pattern is labelled "Other (non-event)" and rejected outright.
**Sentiment** is counted from keyword lists (positive words vs negative words, headline counted double). Mixed or neutral or negative = skipped (the engine is long-only).

**Order in which the Stage 1 gates actually fire** (not the same as the configured bands):
1. Duplicate, rumour, wrong ticker, missing timestamp, uncertain company identity -> reject.
2. Category must be A-D. Macro (E), "Other" and "Unknown" are rejected.
3. Sentiment must be positive.
4. News score must be at least 50.
The configured bands (80 priority, 65 standard, 50 wait, below 50 reject) only matter for the 50 cut-off; 65 is used only for the watchlist.

## Stage 2 - Investment (is this company and this event good enough?)
- **Company score** = average of 7 parts, each a percentile within the sector: revenue growth 15%, earnings growth 15%, operating profitability 15%, cash flow 15%, debt stability 15%, valuation vs peers 10%, sector strength 15%. Bands: High 80 or more, Medium 60-79, Low below 60. Because these are percentiles they centre near 50, so High is rare by design (only 1 of 97 stocks).
- **Event score** = weighted average of: financial impact 30% (the Stage 1 significance number), surprise vs expectations 25% (not observable for general news, so dropped and the rest re-weighted), historical performance of similar events 25% (= 50 + 33 x expected net return in %), persistence 10% (fixed by category: A 70, B 60, D 60, C 40, E 30), market conditions 10% (100 minus market risk). Same bands.
- **Investment matrix:** company High/event High = priority; High/Medium = standard; Medium/High = candidate with extra checks; Medium/Medium = wait; Low/High = high-risk research category; everything else = reject.
- **Evidence rule:** at least 30 similar past events (same source, category, sub-category; falls back to category, then to all news). Fewer = "insufficient evidence", which is explicitly not a loss finding.
- **Expected net return** of those past events (shrunk toward the overall mean, k = 10) must be above zero or the event is rejected.
- **Watchlist** (not tradeable): positive news score at least 65, company score at least 50, event score at least 47, company not distressed.

## Stage 3 - Risk
Risk score = 0.20 volatility + 0.15 liquidity/spread + 0.20 company-specific + 0.15 market/sector + 0.20 portfolio concentration + 0.10 execution. Classes: Low 0-25, Moderate 26-45, Elevated 46-60 (rejected), High above 60 (rejected).

## Stage 4 - Buy
Buy score = 0.20 news quality + 0.25 investment quality + 0.25 expected profitability + 0.20 risk-adjusted opportunity + 0.10 entry quality (gap from previous close). 85+ and Low risk = 10%; 85+ Moderate = 5%; 75-84 Low = 7.5%; 75-84 Moderate = 5%; 65-74 = wait; under 65 or High risk = reject. Then position sizing and every safety limit below must pass.

## Stage 5 - Exit
Stop-loss and target (strategy "C": +2% target, -1% stop - a strategy choice, not an assignment rule), thesis invalidated, 3-trading-day limit, exit score 80+ sell. Exit score = 0.30 thesis deterioration + 0.25 adverse price move + 0.20 negative follow-up news + 0.15 remaining upside + 0.10 market/portfolio risk.

## Hard safety limits (locked)
10% in one stock, 25% in one sector, 0.2% risk per trade, 1% total open risk, 2% daily loss stop, 5% pilot drawdown stop, 10 positions, minimum price $5, minimum daily volume $10M, maximum spread 0.5%, 3 trading days maximum hold, $100,000 start, real-money trading permanently off.

## Disagreements between what is written and what runs (the "bifurcations")
1. **Source credibility table** is configured but unused (code uses 95 / 60 / 0).
2. **Freshness** carries a 15% weight but is always 100.
3. **News bands** 80/65/50 are configured, but only the 50 cut-off (and 65 for the watchlist) act.
4. **Category rule** excludes macro (E) and "Other" outright, which the written rubric lists as valid categories.
5. **Surprise vs expectations** (25% of event score) is silently dropped for general news.
6. **Stage 2 inputs are stale:** prices, volatility and fundamentals stop at 4 Dec 2026.
7. **Gap, volume and price checks** are computed but not enforced at Stage 2 (they are enforced later by the safety limits).
8. **Universe:** the live engine only requests news for the 98 research stocks, so the research list is also the live eligibility list.
