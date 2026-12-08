# Backtesting methodology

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
- Benchmarks: SPY-adjusted returns and a random-entry baseline (200 draws): mean -0.06%, 5-95% range -0.46% to 0.33%.
- Weight search: 400 random buy-score weight/cutoff trials plus the spec weights; selection on train, check on validation, report test.

## Limitations
- ~7 months of news -> low power; subgroup samples are small.
- Rule-based classifier (73.8% / 78.8% audited). Spreads assumed. Exit-score overlay evaluated on daily closes only.
- The Alpha Vantage universe is partial today.
