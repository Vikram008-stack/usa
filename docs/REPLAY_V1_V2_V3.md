# ANCHORLINE V1 vs V2 vs V3 replay

Day 2026-12-16; decision grid (UTC) 15:00, 16:30, 18:00, 19:30; generated 2026-12-17T15:41:50.130Z. All versions use the same stored articles, the same AI signals and the same point-in-time 5-minute bars (SPY benchmark). **No orders were placed.** Costs: 5 bps slippage per side, commission $0.

| Metric | V1 | V2 | V3 |
|---|---|---|---|
| Articles collected | 1555 | 1555 | 1555 |
| Articles reaching AI analysis (status analysed/dropped/skipped) | 154 | 154 | 154 |
| News-to-analysis conversion | 9.9% | 9.9% | 9.9% |
| Signals available (bullish, or net-positive mixed for V3) | 29 | 29 | 29 |
| Analysis-to-investment conversion (pass AI minimums) | 26/29 (89.7%) | 12/29 (41.4%) | 13/29 (44.8%) |
| Investment-to-risk conversion (score >= limited band, sent to risk) | 1/26 (3.8%) | 8/12 (66.7%) | 9/13 (69.2%) |
| Risk-qualified (low/moderate) | 1 | 6 | 7 |
| Watchlisted at some point | n/a | 0 | 0 |
| Watchlist-to-buy conversion | n/a | 0/0 (n/a) | 0/0 (n/a) |
| Simulated entries (buys) | 0 | 6 | 7 |
| Buy-to-completed-trade conversion (target/stop/breakeven hit so far) | 0/0 (n/a) | 6/6 (100.0%) | 7/7 (100.0%) |
| Total completed trades | 0 | 6 | 7 |
| Still open at report time | 0 | 0 | 0 |
| Average holding duration (hours; open positions to last bar) | n/a | 18.3 | 18.9 |
| Net P&L after costs ($, on $100k, primary exits) | n/a | 126 | 65 |
| Maximum drawdown (% of $100k) | n/a | -0.10% | -0.13% |

Primary exits: V1 +6%/-3% with breakeven at +1%; V2/V3 Strategy B (+2%/-1%) with breakeven at +1%.

## Exit strategies on identical entries (V2 and V3)

| Version | Strategy | Entries | Completed | Open | Wins (completed) | Avg net return % | Net P&L $ | Max DD % |
|---|---|---|---|---|---|---|---|---|
| V2 | A | 6 | 6 | 0 | 2 | -0.05 | 13 | -0.06 |
| V2 | A+BE | 6 | 6 | 0 | 2 | -0.05 | 13 | -0.06 |
| V2 | B | 6 | 6 | 0 | 3 | 0.45 | 126 | -0.10 |
| V2 | B+BE | 6 | 6 | 0 | 3 | 0.45 | 126 | -0.10 |
| V2 | C | 6 | 4 | 2 | 1 | 0.39 | 128 | -0.11 |
| V2 | C+BE | 6 | 4 | 2 | 1 | 0.39 | 128 | -0.11 |
| V3 | A | 7 | 7 | 0 | 2 | -0.16 | -43 | -0.09 |
| V3 | A+BE | 7 | 7 | 0 | 2 | -0.16 | -43 | -0.09 |
| V3 | B | 7 | 7 | 0 | 3 | 0.24 | 65 | -0.13 |
| V3 | B+BE | 7 | 7 | 0 | 3 | 0.24 | 65 | -0.13 |
| V3 | C | 7 | 5 | 2 | 1 | 0.11 | 49 | -0.15 |
| V3 | C+BE | 7 | 5 | 2 | 1 | 0.11 | 49 | -0.15 |

## Why candidates did not convert (counts of signal-time rejections)

- **V1:** not on 90-name list (25); below AI minimums (conf 0.6 / importance 5) (3); news older than 18h (1)
- **V2:** no valid market data at that time (4); risk elevated (reassess) (2); below AI minimums (relevance/confidence/importance) (1)
- **V3:** no valid market data at that time (4); risk elevated (reassess) (2); below AI minimums (relevance/confidence/importance) (1)

## Remaining bottleneck

Upstream of every rubric: of 1555 articles only 154 (9.9%) reached AI analysis, and those produced 29 usable bullish/net-positive signals. The binding constraint is AI analysis throughput on the free Gemini quota (about 60 calls a day, 12 articles per call), followed for V1 by its fixed 90-name list (25 of 29 signals rejected). Within V2/V3 the threshold changes add only 1 candidate to risk assessment; lowering AI minimums further is not the lever. The next lever is analysing more articles per day, not looser scores. No threshold is lowered automatically to meet the daily target.

## Limitations

- One session (2026-12-16) of stored news: sample sizes are tiny; none of the profitability numbers is statistically meaningful.
- AI signals were produced after the decision times (look-ahead on AI timing only; each signal only uses articles published before the decision time).
- Risk stage uses an assumed 0.10% spread and fresh quote; live trading applies the real 0.4% spread, quote-age and price checks.
- V1's day-move >4% gate cannot be reproduced point-in-time, so V1 counts are an upper bound.
- "Completed" means target, stop or breakeven stop hit within the data window; most positions have had less than one session.
- Free Gemini quota limits how many articles are analysed; the same signals are used for all versions.
- Mixed/neutral "net positive" signals only exist for articles analysed after this field was added.
