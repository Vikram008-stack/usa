# ANCHORLINE V1 vs V2 replay

Decision time (as-of): 2026-12-16T14:34:26.000Z. Generated 2026-12-16T14:40:26.469Z. Point-in-time: only articles published before the as-of time, bars up to the as-of time for market confirmation. **No orders were placed.**

| Metric | V1 | V2 | Difference |
|---|---|---|---|
| News collected (published before decision time) | 449 | 449 | +0 |
| Ticker identified | 339 | 339 | +0 |
| Eligible universe | 42 | 118 | +76 |
| Source verified | 21 | 118 | +97 |
| Fresh enough (V1 18h / V2 24h from first tradable) | 21 | 118 | +97 |
| AI analysed (V1 actual so far / V2 this replay run) | 3 | 31 | +28 |
| AI failures (calls) | 5 | 1 | -4 |
| Bullish opportunities (verified quote) | 3 | 3 | +0 |
| Investment qualified (V1: conf+imp; V2: +relevance>=70) | 2 | 2 | +0 |
| Watchlisted | n/a (no watchlist) | 0 | — |
| Watchlist promoted | n/a | 0 | — |
| Risk qualified | n/a | 0 | — |
| Buy qualified | 0 | 0 | +0 |
| Simulated entries | 0 | 0 | +0 |
| Simulated completed cycles | 0 (window too short) | 0 (window too short) | — |
| Average holding period | n/a | n/a | — |
| Net return after costs (entries so far, marked to market) | see below | see below | — |
| Maximum drawdown | see below | see below | — |

## Exit strategies on V2 shadow entries (n=0; bars since decision time; 5 bps slippage per side assumed; commission 0)

| Strategy | entries | wins closed | still open | avg net return % | worst adverse excursion % |
|---|---|---|---|---|---|
| A | 0 | 0 | 0 | n/a | n/a |
| B | 0 | 0 | 0 | n/a | n/a |
| C | 0 | 0 | 0 | n/a | n/a |
| D | 0 | 0 | 0 | n/a | n/a |
| E (V1 baseline) | 0 | 0 | 0 | n/a | n/a |

## Five largest conversion losses

V1 (stored articles): off_universe 132; no_symbol 98; untrusted_source 21; dead_link 18; duplicate 13

V2 ineligible securities: SPTJF: not tradable on Alpaca 2; INTJ: price $2.50 <= $5 2; FGL: price $0.71 <= $5 2; AIIO: avg dollar volume $2.3M < $10M 1; AZI: price $0.10 <= $5 1

V2 candidates not bought: waiting_data: no artificial score assigned (2); skipped: company relevance # < # (1)

V1 gate failures on the same AI output: not on 90-name list 2

## V2 shadow stage counts

{"evaluated":2,"bought":0,"shadow_buy":0,"watch":0,"skipped":0,"expired":0,"waiting_data":2}

Extraction run: {"considered":72,"ineligible":41,"dead":0,"ai_items":31,"signals":6,"ai_failed_batches":0,"quote_retried":0,"alt_source":0}

## Threshold changes (V1 -> V2)

| Parameter | V1 | V2 proposed | Reason | Affected events | Net-performance change | Status |
|---|---|---|---|---|---|---|
| Max article age | 18h | 24h (from first tradable moment) | overnight news was expiring before the open | 2 | not measurable | UNVALIDATED |
| Universe | ~90 names | verified: US exchange, tradable, >$5, ADV>=$10M | 267 articles were dropped as off-list | 76 more eligible articles | not measurable | UNVALIDATED |
| Symbols per article | 2 | 5 | multi-company releases dropped | 0 | not measurable | UNVALIDATED |
| Missing tickers | none | verified name/alias match | 127 articles had no symbol | 0 resolved | not measurable | UNVALIDATED |
| Source gate | tier 1-3 | score>0, aggregator needs confirmation | verified specialist outlets | 4 | not measurable | UNVALIDATED |
| Exits | +6%/-3% | +2%/-1% (B), breakeven +1% | targets unrealistic in a short window | 0 entries simulated | see table (tiny sample) | UNVALIDATED |
| Sizing | 8% flat | 2-7.5% by score and risk | risk-scaled | 0 | not measurable | UNVALIDATED |

## Limitations

- Almost all stored articles are overnight; market confirmation is evaluated at the first part of the 16 Dec session only.
- Free Gemini quota limits how many articles can be analysed per day; V2 replay AI sample is the top-priority items only.
- Returns above come from minutes/hours of price path, not completed 1-3 day cycles: they say nothing about profitability.
- No closed pilot trades exist yet, so publisher-trust learning and net-performance change are not measurable.
- Eligibility uses current SIP daily bars (ending 20 min ago), a negligible look-ahead for same-day articles.
- V1 "historical expected-return gate" from the earlier Python system does not exist in this engine, so nothing was changed there.
