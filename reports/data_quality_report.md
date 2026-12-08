# Data quality report (2026-12-08)

| dataset                                    | required                               | source                   | status         | coverage                                                 | limitations_and_notes                                                                                                             |
|:-------------------------------------------|:---------------------------------------|:-------------------------|:---------------|:---------------------------------------------------------|:----------------------------------------------------------------------------------------------------------------------------------|
| Stock universe                             | 100 liquid US stocks across 11 sectors | analyst-curated list     | PARTIAL        | 98 stocks + 15 ETFs                                      | 98 not 100; current large caps (survivorship bias); no point-in-time index constituents                                           |
| Daily prices                               | 3+ years before pilot                  | Alpaca SIP               | AVAILABLE      | 2021-01-04 to 2026-12-04                                 | adjusted + raw close; SIP works on this plan for history                                                                          |
| Minute prices                              | minute OHLCV                           | Alpaca SIP               | PARTIAL        | 2026-04-01 to 2026-12-07 (stocks+ETFs)                   | only the news window; earnings events before 2026 are simulated on daily bars                                                     |
| Bid/ask quotes                             | historical quotes                      | Alpaca                   | NOT DOWNLOADED | probe confirmed access; not bulk-downloaded              | spreads are ASSUMED by dollar-volume tier (2-8 bps/side); Stage 3 spread rule untestable                                          |
| Trades / halts                             | trades, halts                          | Alpaca                   | NOT DOWNLOADED | -                                                        | halt rule not backtested                                                                                                          |
| News                                       | 3+ years, all categories               | Alpaca News              | PARTIAL        | 2026-04-29 to 2026-12-07; 24824 articles; 1 publisher(s) | history starts 2026-04-29 on this account; single publisher; timestamps quantised to :01/:31 batches                              |
| Financial statements                       | point-in-time fundamentals             | SEC EDGAR XBRL           | AVAILABLE      | 217183 facts, 98 symbols                                 | each fact carries its filing date; Q4 derived values not reconstructed; market cap/valuation approximated with price / annual EPS |
| Earnings release timestamps                | event times                            | SEC EDGAR 8-K Item 2.02  | AVAILABLE      | 2021 onwards, accepted timestamps                        | -                                                                                                                                 |
| Analyst EPS expectations                   | actual vs expected                     | Alpha Vantage (free)     | PARTIAL        | 25 of 98 symbols (25 calls/day)                          | rerun daily to complete; estimates are not point-in-time snapshots                                                                |
| Analyst revenue expectations               | consensus revenue                      | none free                | UNAVAILABLE    | -                                                        | revenue-surprise subcase not backtestable                                                                                         |
| Management guidance history                | guidance / revisions                   | none free (filings text) | UNAVAILABLE    | -                                                        | guidance subcase only via headline keywords (raises/lowers)                                                                       |
| Macro: rates, VIX, inflation, jobs, GDP    | economic data                          | FRED / ALFRED            | AVAILABLE      | 2020 onwards; revised series carry vintage dates         | BLS/BEA/Fed not queried separately (FRED mirrors them)                                                                            |
| Corporate actions                          | splits/dividends                       | Alpaca adjusted bars     | PARTIAL        | reflected in adjusted prices                             | no separate corporate-action table downloaded                                                                                     |
| Market beta, sector correlation, ATR, gaps | risk metrics                           | derived from daily bars  | AVAILABLE      | rolling windows                                          | -                                                                                                                                 |
| Execution prices / slippage                | historical execution                   | none                     | UNAVAILABLE    | -                                                        | slippage modelled (tiered half-spread; stops pay 2x); no real fills exist                                                         |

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
