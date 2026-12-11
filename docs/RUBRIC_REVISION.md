# ANCHORLINE five-stage rubric: revision, tests and what is still unvalidated

**Which implementation the deployed worker uses.** `anchorline_app/worker.py` calls `anchorline_app/decision.py::run_pipeline`, which uses the scoring modules `anchorline/engine.py`, `decide.py`, `features.py` and `classify.py` plus the active `brain` configuration (version 1). Stages 1-4 are therefore live. **Stage 5 "exit score" is NOT in the deployed worker**: it exists only in the research overlay `anchorline/run_all.py`. The deployed exit logic is stop, target and the 3-trading-day deadline (`worker.py::manage_exits`).

**Origin labels.** The assignment PDF could not be found on this machine, so "Assignment requirement" below means a requirement you stated in your briefs ($100,000 start, 10% in one company, 3 trading days, a news-linked written reason, paper only, 20 trades). Everything else is labelled "Strategy choice (unvalidated)". Please cross-check.

## 1. The rubric in one table (live logic after this revision)

| Stage | Question it answers | Inputs and effective weights | Pass / Watch / Skip / Sell rule | Assignment requirement or strategy choice | What changed and why |
|---|---|---|---|---|---|
| **1 News** | What happened, which company, is the evidence credible enough to investigate? | News score = 25% source credibility + 25% financial significance + 20% company relevance + 15% confirmation + 15% freshness. **Effective today:** credibility is 95 / 60 / 0 by headline wording (the configured 100/95/85/75/40/0 table is not used); freshness is a constant 100 (so its 15% does nothing). | **Pass** if no mandatory rejection and score >= 50 and sentiment is not clearly negative. **Skip** for duplicate, rumour, wrong company, no publication time, or when the four questions find no supported reason (e.g. analyst opinion alone, scheduled notice, "could not determine what happened"). The 65 and 80 bands label the decision but do not stop events. | News-linked written reason: assignment. Everything else, including the 50 cut-off, long-only, categories: strategy choice. | **Deployed:** "Other event" and "Unclassified" replace the blanket non-event rejection; a credible Other or macro event with the company named in the headline can advance; neutral/mixed sentiment no longer stops an event (only clearly negative does); every decision records the four answers, the deciding rule and its origin; scheduled notices are no longer scored as results. **Trials, not deployed:** publisher-based credibility, freshness schedule, configured bands. |
| **2 Investment** | Does this support a plausible gain after costs within three trading days? | Company score (7 sector-percentile parts) and event score = 30% impact + 25% surprise + 25% historical + 10% persistence + 10% market. **Surprise is never observable for general news**, so the *effective* weights are 40.00% / 33.33% / 13.33% / 13.33% (now recorded on every decision). | **Pass** only if: at least 30 similar past events AND the matrix makes it a candidate AND expected net return after costs is above 0. **Watch** if it fails the matrix but company >= 50, event >= 47, news >= 65. **Skip** otherwise. | Strategy choice (all of it). | **Deployed:** each decision now records which comparison group was used, fallback level, sample size, the past event IDs, shrinkage, estimated net return, and says "INSUFFICIENT EVIDENCE" (not a loss finding) or "historically unprofitable". Missing inputs and the effective weights are recorded. Research-set coverage is a separate field ("Insufficient historical data"). **Not changed:** every cut-off. |
| **3 Risk** | Is this too risky to hold for up to 3 days? | 20% volatility + 15% liquidity + 20% company-specific + 15% market + 20% portfolio concentration + 10% execution. Higher volatility, concentration, thin trading and a weak market all raise the score (tested). | Low <= 25.0, Moderate > 25.0 to 45.0, Elevated > 45.0 to 60.0 (rejected), High > 60.0 (rejected). | Strategy choice. | Boundaries tested without rounding (25.0 Low, 25.1 Moderate, 45.0 Moderate, 45.1 Elevated). The written "26-45 / 46-60" text had gaps; the code was already correct, so the **code stays authoritative**. |
| **4 Buy** | How much, if at all? | Buy score = 20% news + 25% investment + 25% expected profitability + 20% risk-adjusted + 10% entry. Size = the smallest of allocation tier, cash after pending orders, remaining room under the 10% cap, 25% sector room, 0.2% risk budget, 1% of daily volume, 1% total open risk. | 85+ Low risk 10%; 85+ Moderate 5%; 75-84 Low 7.5%; 75-84 Moderate 5%; 65-74 Wait; below 65 or High risk Reject. | **10% in one company: assignment.** Tiers, sector 25%, 0.2% risk and the rest: strategy choice. | Tested: with $8,000 held and $1,500 pending at $100,000, exactly $500 of cap room remains; a 10% position leaves at least $90,000 cash. **Finding (not changed):** historical expected return is counted three times (event score 25%, the >0 gate, buy score 25% through the profit score). |
| **5 Exit** | When must it be sold? | Deployed: price vs stop and target, and the deadline. (Research only: exit score = 30% thesis + 25% adverse move + 20% follow-up news + 15% upside lost + 10% market.) | **Sell** at stop, at target, or at the 3-trading-day deadline (the deadline overrides everything, tested). Never lengthened by any score. | **3 trading days: assignment.** +2% target and -1% stop (strategy C), and every score threshold: strategy choice. | For a $100 entry the trigger prices are $102 and $99 (triggers, not fills; actual fills are recorded separately). "Remaining upside deterioration" measures **upside already lost** (share of the peak gain given back), so more of it correctly raises sell urgency (+9 points between inputs of 20 and 80 at 15%). Direction is right; only the label was misleading. |

## 2. Old versus revised, on the stored 11 Dec session (107 events)

Replay uses only the stored headline, publisher, publication time and ticker, plus research data as it stood (daily bars end 4 Dec). Article summaries were not stored, so the replay's v1 count (16) is lower than the 20 recorded live; the live decisions are unchanged. Counts are replay results, not live decisions.

| Version | Reached investment analysis | Stopped at news | Wait band | Watchlist | Buys |
|---|---|---|---|---|---|
| v1 (as deployed) | 16 | 91 | 0 | 4 | **0** |
| Revised logic (deployed) | 31 | 76 | 0 | 6 | **0** |
| + publisher source identity (trial) | 31 | 76 | 0 | 5 | 0 |
| + freshness schedule (trial) | 31 | 76 | 0 | 4 | 0 |
| + configured bands alone (trial) | 31 | 76 | 0 | 6 | 0 |
| + all three trials together | 19 | 88 | 12 | 5 | 0 |

The all-time set (since 8 Dec) is kept separate: **39 events reached Stage 2 and 0 reached Risk.** Zero buys is a valid result.

## 3. Three real replay examples

1. **CAT (headline: JPMorgan adjusts Caterpillar price target to $880 from $1,000).** v1: rejected as a "non-event category". Revised: *Skipped. JPMorgan lowered its CAT target. We found insufficient evidence to trade on the target change alone.* Only an analyst's opinion changed; no company fact is reported. If the article text cited a separate verifiable development (for example a guidance cut) that development would be assessed alone (tested); a guidance cut is never inferred from the target cut.
2. **Stage 2 watchlist: Johnson & Johnson unit gets FDA approval for blood-cancer treatments.** Both versions: watchlist. Why: company score 55 and event score 62 clear the shortlist floors, but the matrix says Reject (company Low / event Medium). It is following the news and is not tradable. Rule origin: strategy choice.
3. **Changed decision: Costco reports fiscal-2027 first-quarter results.** v1 rejected it only because the headline was neutral. Revised: it advances, and lands on the watchlist (company 54, event 59; matrix Reject because both are Low). A neutral headline can describe a material event; Stage 2 now judges it on evidence.

## 4. Stage 2: which threshold actually blocks candidates (39 all-time, 11 Dec in brackets)

Matrix kept as is, including Medium/Medium = Wait. High 80 unchanged.

| Run | Company band changes | Event band changes | Decision changes | Clear every Stage 2 gate |
|---|---|---|---|---|
| A baseline (60 / 60) | 0 | 0 | 0 | **0** (0) |
| B company 55 only | 9 (8) | 0 | 1 (1) | **0** (0) |
| C event 55 only | 0 | 10 (10) | 1 (1) | **0** (0) |
| D both 55 | 9 (8) | 10 (10) | 5 (5) | **0** (0) |

Lowering a Medium floor moves stocks between bands but none reaches Risk: Medium/Medium is "Wait", the highest event score ever seen is 61 (a "High" event needs 80), and the only High company (Visa, score 80.4) has expected net return of -0.016% over 879 similar events. Relaxing company cut-offs, event cut-offs and the return gate together would let 26 of 39 through, which shows the three gates stack; none of these is validated, so none is deployed.

## 5. Compact table: baseline | trial or correction | events affected | decision impact | deploy or retain

| Baseline value | Trial or correction | Events affected (11 Dec replay) | Decision impact | Deploy / retain |
|---|---|---|---|---|
| Credibility 95/60/0 by wording | Publisher table (SEC 100, official wire/newsroom 95, agency 85, publication 75, secondary 40); 79 secondary, 21 official, 7 publication | 1 changes status | mean news score 67.1 to 63.5 | Retain for testing (table is our mapping; vendor gives no primary-source link) |
| Freshness constant 100 | 100 / 80 / 60 / 40 / 20 by age (30 min, 2 h, 6 h, 24 h) | 2 change status | overnight/pre-open (74 events) mean -7.05 points, worst -9.0; regular hours (33) -0.45 | Retain for testing; show overnight separately before adopting |
| Advance at score >= 50 | Configured bands (65 standard, 50 wait, below 50 skip) | 0 alone; 12 with the other two trials | 12 events would wait instead of advancing | Retain for testing |
| Macro/Other/neutral stop at Stage 1 | Advance with specific supported company impact; negative still stops | 15 newly reach Stage 2 | 0 buys | **Deploy** (logic correction) |
| Analyst/schedule/ownership "non-event" | Other event with plain skip reason | 76 relabelled (Other / Unknown to Other event / Unclassified) | none reach a buy; 15 newly reach Stage 2 mostly through this and the sentiment change | **Deploy** |
| Company Medium floor 60 | 55 | 9 band changes | 0 clear all gates | Retain; no evidence |
| Event Medium floor 60 | 55 | 10 band changes | 0 clear all gates | Retain; no evidence |
| History units | 50 + 33 x return in percentage points: +0.10% = 53.3, -0.10% = 46.7, clipped 0-100 | none | verified | Deploy (test) |
| Surprise input missing | Effective weights 40 / 33.3 / 13.3 / 13.3 recorded | all | none | **Deploy** (disclosure) |
| Risk bands | 25.0 Low, 25.1 Moderate, 45.0 Moderate, 45.1 Elevated | none | code and tests agree | Deploy (tests) |
| 10% cap | $500 room at $8,000 held + $1,500 pending | none | verified | Deploy (test) |
| Upside-lost input | Label corrected; direction kept | research only | none | Deploy (label) |

## 6. Not done or not possible in this task (so you can check the count)

- The assignment PDF was not found, so origin labels follow your briefs and need your cross-check.
- Held-out validation after costs: not available, so **no cut-off, weight or table was changed**.
- Stale inputs (daily bars, fundamentals and VIX end 4 Dec) are now recorded and examined but not refreshed; refreshing needs a rebuild of the research data from Alpaca, EDGAR, FRED and Alpha Vantage, a separate job.
- The replay cannot test "separate development inside article text" for 11 Dec because summaries were not stored; it is covered by unit tests and applies to live articles.
- The triple counting of historical return is reported, not fixed (fixing it means changing weights).
- The live worker requests news for 113 symbols (98 stocks and 15 funds); fund news will mostly be Unclassified.
- Exit score is not part of the deployed worker; adding it would be a new feature, not a correction.
