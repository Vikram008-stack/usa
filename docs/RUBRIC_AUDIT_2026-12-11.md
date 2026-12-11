# ANCHORLINE rubric audit, US/Eastern day 2026-12-11

Read-only audit. No source file or database row was changed. Sources: table `news_events` (journey JSONB), the research files in `data/master`, and the code cited below. Day window = `received_at` between 2026-12-11 05:00Z and 2026-12-12 05:00Z (the dashboard buckets by `received_at` ET, `anchorline_app/views.py:93-94`).

## 1. Summary

| Item | Count |
|---|---|
| Events received in the ET day | 107 (earlier snapshot 106: one more stage-1 reject arrived at 17:10Z; nothing else changed) |
| Stopped at stage 1 | 87 |
| Reached stage 2 ("passed news checks") | 20 |
| Stage 2 outcome | 12 WATCHLIST, 8 REJECTED_LOW_SCORE |
| Reached stage 3 (risk) | 0 |
| Reached stage 4 / qualified | 0 |

Stage-1 stops (87): 37 non-event category, 20 category unknown (19 plus 1 with rumor), 9 neutral sentiment, 6 negative, 3 mixed, 5 unverified rumor (4 plus 1), 8 ticker tag quarantined (7 no alias in text, 1 participant role). A further 18 events scored 65+ at stage 1 but were dropped by the long-only sentiment gate (section 2b).

Why nothing reaches risk, in one line: all 20 fail the stage-2 investment matrix (`decision.py:212-215`) because the event score is Low (19 of 20) or the company score is Low (17 of 20). Even if the matrix were passed, 19 of 20 comparable groups have negative expected net return (`decision.py:216`). The only positive group (TXN, +0.11%, n=52) rests on a misattributed, misclassified headline.

Note on dates: the table still holds 161 rows (54 from 8 Dec). The 107 rows of the day are all stored with `received_at` 14:49Z to 17:10Z on 11 Dec. 37 of them were published on 10 Dec ET, i.e. delivered after a gap of up to about 19 hours (first poll after the open).

## 2a. Every event that passed stage 1 (20)

Common to all rows: price/volatility/ADV/market features come from daily bar 2026-12-04 (last bar in `02_historical_daily_prices.parquet`); VIX as of 2026-12-07; fundamentals = latest SEC filing with filed date <= today (dates in the table); comparable history from `_sim_matrix.parquet` (entries to 2026-12-02). Source for all 107 events is `fiscal.ai`. Decisive rule for all 20 is the stage-2 investment matrix (`decision.py:212-215`, matrix in `engine.py:47-51`); every row is (Low or Medium company) x (Low or Medium event) which maps to Reject, except none reached "Wait". Final stage for all 20 = stage2. Event score parts: surprise is missing for every general-news event (`engine.py:88`), impact = stage-1 materiality (35-75), history is about 45-54 (expected return near zero), persistence 40-70, market 67.

| event_id | ticker | headline | published (UTC) | category / subcategory | news score | company score/band | event score/band | matrix result | expected net return (comparables) | price data date | fundamentals used (latest quarter end / filed) | status | missing evidence or poor opportunity | one-sentence reason |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 141682684-NVDA | NVDA | Aleria Adopts NVIDIA OpenShell Reference Architecture for AI Agent Security | 12-10 20:01Z | B/Strategic partnerships | 76.8 | 72.2 Medium | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-07-26 / filed<=2026-08-26 | WATCHLIST | INVALID INPUT + group evidence slightly negative | The article is about Aleria adopting an NVIDIA architecture; NVIDIA is not the actor, and the comparable group (852 trades) loses 0.03% net on average, so event stays Low. |
| 141808066-MSFT | MSFT | Emergent Software Achieves Microsoft Frontier Partner Specialization | 12-10 21:31Z | B/Mergers and acquisitions | 80.5 | 56.4 Low | 58.3 Low | Reject | -0.057% (n=78) | 2026-12-04 | Q 2026-09-30 / 2026-10-28 | WATCHLIST | INVALID INPUT (misclassified, wrong subject) + negative group | A third-party firm (Emergent Software) earned a Microsoft partner badge; the engine read it as Mergers and acquisitions because 'Emergent' contains 'merge'; Microsoft is not the subject and the event is immaterial. |
| 141808072-LMT | LMT | Lockheed Martin Announces Midcourse Kill Vehicle Demonstration | 12-10 21:31Z | C/Product launches | 90.2 | 47.4 Low | 52.9 Low | Reject | -0.030% (n=819) | 2026-12-04 | Q 2026-09-27 / 2026-10-22 | REJECTED_LOW_SCORE | Poor/immaterial; classification doubtful | A missile-defence test demonstration is filed as a 'Product launch' (materiality 40); company score 47 and event 53 are both Low. |
| 141808073-AMZN | AMZN | Amazon Developing New Mobile AI Devices for 2027 | 12-10 21:31Z | B/Business expansion | 76.8 | 56.8 Low | 54.2 Low | Reject | -0.099% (n=315) | 2026-12-04 | Q 2026-09-30 / 2026-10-30 | WATCHLIST | Poor/immaterial; doubtful event | 'Developing devices for 2027' is a plan, not a completed event (materiality 35); company 57 and event 54 are Low. |
| 141808077-JNJ | JNJ | Johnson & Johnson Unit Gets FDA Approval For Blood Cancer Treatments | 12-10 21:31Z | D/FDA approvals | 82.8 | 56.0 Low | 59.2 Low | Reject | -0.163% (n=50) | 2026-12-04 | Q 2026-09-27 / 2026-10-21 | WATCHLIST | EVIDENCE OF POOR OPPORTUNITY (genuine event) | A real FDA approval (materiality 75) with company score 56 just under Medium 60; the shock was already in the price (first executable +5.3% over prior close) and similar approvals (n=50) lose 0.16% net. |
| 141893388-DIS | DIS | Disney Appoints Jennifer Prince as Head of Commercial Partnerships | 12-10 22:31Z | B/Strategic partnerships | 89.5 | 34.6 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-06-27, FY 2026-10-03 / 2026-11-17 | REJECTED_LOW_SCORE | INVALID INPUT (misclassified) | An executive appointment is read as 'Strategic partnerships' because the job title contains 'Partnerships'; company score 35 is Low. |
| 142040500-META | META | Meta Expands Muse AI Agent to European Union | 12-11 00:01Z | B/Business expansion | 76.8 | 70.1 Medium | 54.2 Low | Reject | -0.099% (n=315) | 2026-12-04 | Q 2026-09-30 / 2026-11-02 | WATCHLIST | Poor/immaterial | A regional rollout of an AI feature (materiality 35, Business expansion) has a Low event score; company is Medium (70) but Medium x Low = Reject. |
| 142041415-AVGO | AVGO | Broadcom Reports October-Quarter Financial Results and Raises AI Revenue Guidance | 12-11 01:01Z | A/Future guidance | 95.5 | 56.3 Low | 61.0 Medium | Reject | -0.125% (n=163) | 2026-12-04 | Q 2026-08-02 / 2026-09-10 | WATCHLIST | MISSING EVIDENCE + poor historical evidence (best-quality event) | Genuine earnings with raised guidance (materiality 75, event Medium 61), but company score is Low (56) from the August-quarter filing (the new quarter is not in the data), surprise vs consensus is unavailable, and similar events (n=163) lose 0.12% net. |
| 142041416-MA | MA | Mastercard Partners with Credit Card Association of the Philippines for Anti-Fraud Campaign | 12-11 01:01Z | B/Strategic partnerships | 76.8 | 59.5 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-09-30 / 2026-10-29 | WATCHLIST | Poor/immaterial; misclassified | An anti-fraud awareness campaign is treated as a strategic partnership (materiality 35); company 59.5 is just under Medium and event 55 is Low. |
| 142148876-TXN | TXN | SEALSQ Highlights Growth Strategy Including Texas Instruments Agreements | 12-11 11:31Z | C/Cybersecurity incidents | 79.8 | 41.0 Low | 56.7 Low | Reject | +0.110% (n=52) | 2026-12-04 | Q 2026-09-30 / 2026-10-23 | REJECTED_LOW_SCORE | INVALID INPUT (wrong ticker subject, wrong category) | The article is about SEALSQ and merely mentions TI agreements; it is filed under 'Cybersecurity incidents' (a group with +0.11% history, n=52), which is a meaningless comparison; company score 41 is Low. |
| 142149299-COST | COST | Costco Intends to Open 33 New Warehouses in Fiscal 2027 | 12-11 11:32Z | B/Business expansion | 73.0 | 54.0 Low | 54.2 Low | Reject | -0.099% (n=315) | 2026-12-04 | Q 2026-05-10, FY 2026-08-30 / 2026-10-07 | WATCHLIST | Poor/immaterial | Plan to open 33 warehouses (hedged wording, confirmation 55, materiality 35) is routine for Costco; company 54 and event 54 are Low. |
| 142190847-AMZN | AMZN | Amazon Launches 'Alexa for Shopping' AI Assistant on Amazon.in | 12-11 13:01Z | C/Product launches | 90.2 | 56.8 Low | 52.9 Low | Reject | -0.030% (n=819) | 2026-12-04 | Q 2026-09-30 / 2026-10-30 | WATCHLIST | Poor/immaterial; doubtful event | 'Developing devices for 2027' is a plan, not a completed event (materiality 35); company 57 and event 54 are Low. |
| 142191412-T | T | AT&T CEO John Stankey Signals Openness to Additional Satellite Partnerships | 12-11 13:01Z | B/Strategic partnerships | 76.8 | 32.6 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-09-30 / 2026-10-21 | REJECTED_LOW_SCORE | Poor / not an event | A CEO signalling 'openness' to partnerships is not a deal; materiality 35, company 33 and event 55 are Low. |
| 142191424-WMT | WMT | Lowe's and Walmart Announce Partnership for Appliance Sales | 12-11 13:01Z | B/Strategic partnerships | 89.5 | 34.1 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-10-31 / 2026-11-30 | REJECTED_LOW_SCORE | Poor/immaterial | A Lowe's-Walmart appliance partnership has no disclosed value (materiality 35); company score 34 is Low. |
| 142257845-AXP | AXP | American Express Launches Amex Offers Integration with ChatGPT | 12-11 14:31Z | C/Product launches | 90.2 | 57.3 Low | 52.9 Low | Reject | -0.030% (n=819) | 2026-12-04 | Q 2026-09-30 / 2026-10-23 | WATCHLIST | Poor/immaterial | A consumer-feature integration (Amex Offers in ChatGPT, materiality 40); company 57 and event 53 are Low. |
| 142257853-TMUS | TMUS | Serve Robotics and T-Mobile Announce Strategic Partnership to Advance Physical AI | 12-11 14:31Z | B/Strategic partnerships | 89.5 | 45.8 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-09-30 / 2026-10-28 | REJECTED_LOW_SCORE | INVALID INPUT (counterparty) + poor | The article is about Serve Robotics partnering with T-Mobile; materiality 35, company 46 Low; first executable already +6.0% over prior close. |
| 142356232-META | META | Meta Launches 'Edits Plus' Subscription for Video Editing App | 12-11 16:01Z | C/Product launches | 90.2 | 70.1 Medium | 52.9 Low | Reject | -0.030% (n=819) | 2026-12-04 | Q 2026-09-30 / 2026-11-02 | WATCHLIST | Poor/immaterial | A regional rollout of an AI feature (materiality 35, Business expansion) has a Low event score; company is Medium (70) but Medium x Low = Reject. |
| 142356241-AMZN | AMZN | OLEHENRIKSEN Skincare Launches on Amazon Beauty | 12-11 16:01Z | B/Business expansion | 89.5 | 56.8 Low | 54.2 Low | Reject | -0.099% (n=315) | 2026-12-04 | Q 2026-09-30 / 2026-10-30 | WATCHLIST | Poor/immaterial; doubtful event | 'Developing devices for 2027' is a plan, not a completed event (materiality 35); company 57 and event 54 are Low. |
| 142357368-RTX | RTX | RTX Launches New Software Solution for Critical Communication | 12-11 16:02Z | C/Product launches | 90.2 | 48.9 Low | 52.9 Low | Reject | -0.030% (n=819) | 2026-12-04 | Q 2026-09-30 / 2026-10-20 | REJECTED_LOW_SCORE | Poor/immaterial | A minor software launch (materiality 40); company 49 and event 53 Low; first executable +5.6% over prior close. |
| 142357370-LOW | LOW | Lowe's Enters Partnership with Walmart for Appliance Sales | 12-11 16:02Z | B/Strategic partnerships | 89.5 | 53.1 Low | 55.0 Low | Reject | -0.028% (n=852) | 2026-12-04 | Q 2026-10-30 / 2026-11-25 | REJECTED_LOW_SCORE | Poor/immaterial (duplicate story) | Same Lowe's-Walmart partnership as the WMT row; company 53 and event 55 are Low. |

Counts of the classification column: genuine event with evidence of a poor opportunity: 1 (JNJ); poor or immaterial news (low materiality, low company/event scores) with a defensible classification: 10 (LMT, AMZN-devices, META x2, MA, COST, T, WMT, AXP, RTX, LOW counted as duplicate story; AMZN-Alexa also, so about 11); invalid input (wrong subject, wrong ticker or wrong category): 5 (NVDA, MSFT, DIS, TXN, TMUS) plus AMZN-OLEHENRIKSEN shown as poor in the table but really a third-party brand; missing evidence on an otherwise good event: 1 (AVGO). Exact per-row labels are in the table; counts are approximate where a row carries two labels.

Gap vs prior close at the first executable price (from `stage2.priced_in`): JNJ +5.3%, TXN +6.8%, TMUS +6.0%, RTX +5.6%, META +4.8%, AVGO +3.7%. The static gate "gap > 3%" exists (`anchorline/decide.py:123-124`) but is not enforced live (defect D6).

## 2b. Stage-1 band passers dropped before stage 2 (18, for completeness)

Score >= 65 but rejected by "long-only engine: sentiment is not positive" (`decision.py:178-179`). Sentiment is a plain keyword count (`classify.py:93-98`, `decision.py:107-109`), so absence of keywords yields "neutral":
- Costco "Reports Fiscal 2027 First Quarter Operating Results" (A / Earnings surprise, score 91.0): zero positive and zero negative hits, so neutral. This is a real earnings release; the engine has no figures or consensus, so this is MISSING EVIDENCE, not evidence of a poor outcome.
- Merck "Positive EU CHMP Opinion" (x2, score 91.0): classified D / Lawsuits, sentiment "mixed" (1 positive, 1 negative hit). Misclassified; missing evidence.
- Others neutral: META reach limits, CSCO platform and security fix, NVDA CEO hearing, GS subsidiary ETF liquidation (classified "Subsidies" from the word "Subsidiary"), AT&T/Ericsson Cloud RAN, Visa Paris data centre, ORCL Gartner leader, GE insider sale. Negative: MSFT outage study and security update, NVDA congress hearing, LIN stabilisation notice (classified "Lawsuits"), AMD investigation, COST scheduled earnings release (negative from "Scheduled"?). Mixed: TMO IND submission.

## 3. Demonstrable defects

D1. Price and volatility data are stale (4 trading sessions).
- `decision.py:187` sets `today` = now (ET); `features.py:42-51` takes the last bar strictly before today from `data.daily_by_symbol()` (`data.py:18-34`), which reads the static file `data/master/02_historical_daily_prices.parquet` (mtime 8 Dec, last bar 2026-12-04, identical for all 113 symbols). Sessions 7, 8, 9, 10 Dec are missing; VIX is last 2026-12-07 (`data.py:64`); fundamentals last filed 2026-12-03.
- Impact, measured: live previous close (Alpaca snapshot, stored in `priced_in.prev_close`) vs the 4 Dec close used for ATR/ADV/ret/PE/sector strength: NVDA -9.6%, LOW -4.7%, TXN -4.4%, JNJ -4.1%, TMUS -4.0%, META +3.8%, COST -3.5%. NVDA's price feature is 138.81 while the live prior close is 125.44. Valuation (PE uses the 4 Dec price, `features.py:177`), sector strength (`features.py:201-207`, 60/120-day returns), ATR, ADV, beta and market state are therefore all computed on old data. This does not change the stage-2 verdicts here (they are decided by event score and matrix) but it feeds the company score (valuation 10% and sector 15%) and would feed stage 3.
- Mixed price basis: entry/gap uses the live ask and live prev close (`decision.py:197-198`, `worker.py:50`), risk uses the old bars.

D2. Substring regex matches cause wrong sub-cases.
- `classify.py:77` `("Mergers and acquisitions", r"acqui|merger|merge")` has no word boundaries; it matches "Emergent" in "Emergent Software Achieves Microsoft Frontier Partner Specialization" (MSFT row). Applied at `decision.py:101-104` (first matching sub-case wins). The V2 fix exists at `anchorline_app/materiality.py:22` (`\b(acquir\w+|...)\b`) but is only used by research (`research_v2.py:21`), not by `decision.py`.
- Same family: `classify.py:88` `r"\bban|sanction|regulator"` matches "Bank/Banner"; `classify.py:87` `subsid` matches "Subsidiary" (GS row in 2b); `classify.py:86` `fine` matches "define/refined"; `classify.py:79` `order` matches "border". Docstring at `materiality.py:5-9` lists them as known.
- Category regex `classify.py:72` ends with `ai\b` (no leading boundary): "AI" and any word ending in "ai" (Dubai, Hawaii, Thai) become Product and technology.
- `classify.py:68` category B matches "partner" anywhere, so job titles ("Head of Commercial Partnerships", DIS row) and campaigns (MA row) become Strategic partnerships.

D3. Wrong or unverified subject for the ticker.
- Tickers come from the vendor tag: `worker.py:124` creates one event per tagged symbol.
- `identity.py:73-116` verifies only that an alias appears in the headline, then tests contract-customer and advisor roles. It never tests whether the tagged company is the grammatical subject, so a company named as an object, platform or counterparty is `CONFIRMED / subject` (`identity.py:116`). Examples in the 20: NVDA (Aleria adopts NVIDIA), MSFT (Emergent Software earns a Microsoft badge), TXN (SEALSQ mentions Texas Instruments), TMUS (Serve Robotics partners with T-Mobile), AMZN-OLEHENRIKSEN (a brand launching on Amazon).
- `decision.py:115-119`: relevance = 100 when the name appears anywhere in the headline, regardless of role.

D4. Freshness hard-coded, ingestion lag ignored.
- `decision.py:145,149` use `W["freshness"] * 100` and `"freshness": 100` for every article; 15% of the news score is a constant. Of the 20, 9 were published 5 to 19 hours before the first poll that processed them (e.g. NVDA published 2026-12-10 20:01Z, received 2026-12-11 14:49Z). The comparison against the first executable price is unaffected, but freshness never lowers the score.

D5. Event and company scoring structure makes the upper bands near-unreachable for general news (design, not a data error).
- `engine.py:88` sets surprise to NaN for non-earnings news and `decide.py:80-82` re-normalises the weights (this is not treated as zero, so it is not a "missing = low" defect). With surprise removed, history at zero expectancy (about 50) and market 67, the best possible event score at materiality 100 is about 76-79, below the High cut of 80 (`brain.py:72`, `engine.py:43-44`); High needs expected net return of at least +0.45%. Medium (60) needs materiality of about 64 or more, i.e. earnings, guidance or FDA events (SIG_BASE `classify.py:104-108`); partnerships and launches have base 35-40 (`classify.py:104-109`).
- Company score is the average of seven sector-percentile ranks (`features.py:210-233`), so it regresses to 50: for 2026-12-11, 1 of 97 universe stocks is High (V, 80.4), 12 are Medium, 84 are Low (mean 49.5, max 80.4). Matrix rows needing Medium or High event with company High, or High event, are almost never available (`engine.py:47-51`).
- `decide.py:77` maps expected return linearly around 50 (`50 + x*100*33`); comparable groups sit at -0.03% to -0.16%, so history contributes about 45-49 and never lifts a score.

D6. Static gates computed but not enforced in the live path.
- `decision.py:200-201` calls `D.gates()` and reads only `r.stage2_decision`; `reject_reason` (price < 5, ADV < 10M, gap > 3%, `decide.py:115-124`) is never examined in `run_pipeline`. Six of the 20 have a first-executable gap above 3%. Fixing this can only add rejections, not trades.

D7. Missing inputs, as coded.
- Handled correctly: missing surprise is re-normalised (D5); missing company part (AT&T `cq_debt`) is re-normalised (`features.py:227-229`).
- Treated as a score, not as missing: `features.py:238-239` missing volatility = 50 (neutral); `features.py:247` missing ADV = 100 (worst liquidity); `features.py:222` negative EPS = valuation 0; `decide.py:86` missing company score = 0 (guarded live by `decision.py:190`); `engine.py:92-96` missing entry price = 0. Stage 1: `decision.py:117` relevance 15 when no alias is found (also rejected by `decision.py:118-119`); `decision.py:121` confirmation 70 by default.
- Earnings releases with no figures (Costco) score "neutral" by keyword, which is then rejected as non-positive; nothing records "figures unavailable".

D8. Revenue-scale significance is rarely available.
- `decision.py:131-138` only scales Business-deals significance when a dollar amount is parsed (`classify.py:136-142`) and annual revenue exists; none of the 20 had a deal value (`deal_value_usd` null), so partnerships stay at base 35.

D9. Duplicates.
- The same story creates separate events for each tag and for repeated deliveries (Lowe's/Walmart x2 tickers; Merck CHMP x2 at 14:31Z and 17:01Z), so counts overstate distinct events.

## 4. Missing evidence versus evidence of a poor opportunity

- Evidence of a poor opportunity (data supports it): JNJ (a genuine, material FDA approval; 5.3% already priced in; 50 comparables net -0.16%); and, at group level, the 19 negative comparable averages of 50 to 852 trades after costs. These comparables use the same keyword classifier, so they carry the same classification error.
- Missing or invalid evidence: NVDA, MSFT, DIS, TXN, TMUS, AMZN-OLEHENRIKSEN (wrong subject or wrong category: the decision is not about the stated company/event); AVGO (company score on pre-release fundamentals, no consensus for surprise); Costco results and Merck CHMP (stage-1 drops because the sentiment is keyword-only).
- Immaterial news (poor by the engine's own rubric, but the rubric reads from headlines only): LMT, AMZN devices, META x2, MA, COST, T, WMT/LOW, AXP, RTX.

## 5. Proposed minimal fixes (not implemented), ordered by evidence

1. Refresh the research pack so daily bars, VIX and filings run to the previous close (D1). Reload `price_daily`/parquet from Alpaca daily bars through 2026-12-10, and fail the stage-2 data check (`decision.py:190`) with BLOCKED_MISSING_DATA when the last bar is more than 1 trading day old. Evidence: 4 missing sessions, NVDA price -9.6%.
2. Port the word-boundary sub-case matching from `materiality.py:22-34` (V2 `refine_subcase`) into `classify_one` (D2); remove `ai\b` unbounded match. Evidence: MSFT row, GS row.
3. Add a subject test to `identity.check`: the tagged alias must appear before the first headline verb or be a named party in "X and Y" / "X with Y" structures; otherwise status becomes QUARANTINED with role "object/counterparty/third party" (D3). Evidence: 5 rows of the 20.
4. Compute freshness from `received_at - created_at` (D4) rather than a constant.
5. Enforce `reject_reason` for hard gates (gap, ADV, price) in `run_pipeline` (D6); this only adds rejections.
6. Record "figures unavailable" explicitly for earnings releases (Costco) and use the 8-K/earnings tables (`earnings_av.py`, `edgar.py`) for surprise where present, instead of keyword sentiment (D7). Keep unknown as UNKNOWN, not neutral.
7. Do not change thresholds, bands or risk limits on this evidence. D5 should be examined with the comparison below before anyone considers changing a band; any change must come from out-of-sample results, not from the goal of getting trades through.

## 5b. Comparison plan, old versus corrected decisions on the same data

- Freeze inputs: the 107 stored events of 2026-12-11 (headline, source, tag, `created_at`) plus the stored live quotes in `journey.stage2.priced_in`; keep the old journey as the baseline (read-only).
- Replay in a scratch process (no DB writes): run `classify_one`/`run_pipeline` with (a) current code, (b) code with fixes 2-4 (classification, subject, freshness), (c) plus fix 1 with a refreshed price pack, (d) plus fix 5. Use the same config version 1 and the same comparable history so only one change moves at a time.
- Report per event: old and new category, subcategory, subject status, news/company/event score, matrix result, exp_net, final stage, reason. Aggregate: funnel counts per variant, number of status flips, and per-defect attribution (which fix flipped which event).
- Evidence checks: (i) manual review of the 20 stage-2 events and the 18 sentiment drops against the table above; (ii) re-run the historical backtest (`anchorline/validate.py`, `sim.py`) on the corrected classifier so comparable groups use the same rules; compare group expected returns before and after; (iii) include the quarantine list (`identity.py:137-142`) so the corrected tags are excluded from comparable statistics.
- Success = fewer wrong classifications and identity errors, and decisions that move only for documented reasons. Whether any event reaches stage 3 is an outcome to report, not a target.

## 6. Top defects (file:line)

1. `anchorline/data.py:18-34` / `data/master/02_historical_daily_prices.parquet` with `anchorline/features.py:42-51` and `anchorline_app/decision.py:187`: bars end 2026-12-04, four sessions stale (NVDA -9.6% since).
2. `anchorline/classify.py:77` (also `:86-88`, `:79`, `:72`): unbounded regexes; "Emergent" becomes Mergers and acquisitions; fixed form exists only in research at `anchorline_app/materiality.py:22`.
3. `anchorline_app/identity.py:73-116` and `anchorline_app/worker.py:124`: vendor tag trusted; no subject test (NVDA, MSFT, TXN, TMUS, AMZN rows).
4. `anchorline_app/decision.py:145,149`: freshness constant 100.
5. `anchorline_app/decision.py:200-201`: `reject_reason` gates (gap, ADV, price) computed and ignored.
6. `anchorline/engine.py:88` with `anchorline/decide.py:77-82` and `anchorline/features.py:210-233`: structure leaves event High and company High almost unreachable for general news (97 stocks: 1 High, 12 Medium).
