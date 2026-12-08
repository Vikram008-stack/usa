# ANCHORLINE V2: status report (8 Dec 2026, IST)

Safety posture: paper/shadow only. Real-money execution is hard-disabled in code (`SAFETY_LOCKED["real_money_execution"] = False`, checked first in `may_submit`). No safety limit was changed. The historical zero-trade result stands and was not bypassed.

## Startup (actual commands, from the project folder)
```powershell
pip install -r requirements.txt
python -m anchorline_app.worker          # live worker (Mode B shadow by default); leave running
python -m uvicorn anchorline_app.api:app --host 127.0.0.1 --port 8710
```
Open http://127.0.0.1:8710. Tests: `python -m pytest tests -q` (80 pass, mocked broker, no network).
Rebuild deliverables: `python -m anchorline_app.build_v2_docs`.

## Feature status
### Implemented and tested
- Zero-trade funnel with distinct statuses (BLOCKED_MISSING_DATA, BLOCKED_INSUFFICIENT_EVIDENCE, REJECTED_LOW_SCORE, REJECTED_RISK, REJECTED_NEGATIVE_EXPECTANCY, WAITING_CONFIRMATION, QUALIFIED); verified against 3,452 candidates.
- Master Brain versioning: draft / activate / rollback / diff / change log / Excel export; locked safety rules; validation.
- Deterministic safety engine (position, sector, risk-per-trade, aggregate risk, daily loss, drawdown, ADV, spread, price, data age, kill switch).
- Operating-mode gate A/B/C/D: C needs typed arming phrase and $2,500 cap; D blocked without a validated, approved configuration.
- Alpaca paper adapter (paper host only, idempotent client order IDs, no blind retry, unknown-state resolution, reconciliation) tested against a mock broker.
- 256-combination financial-results matrix; statistics only where real observations exist (3 combinations).
- Worker loop: news polling, dedupe, missing-data handling, shadow positions, stop/target/3-day exits, heartbeat, kill-switch trip on reconciliation mismatch, error logging without payloads.
- API for all ten pages, CSRF-style header and origin guard, no credential exposure.
- All ten pages render against the live backend with no console errors (browser-checked).

### Added after the first report (8 Dec, later)
- **Figma applied** (file inspected via the Figma tools; 5 of 10 pages are designed): Command Centre, News Intelligence, Investment Analysis, Risk Management, Buy Decisions follow its layout. The other five pages (Positions, Backtesting, Master Brain, Health, Audit) have no design and reuse the same theme. The design's numbers are illustrative; every figure shown is bound to the backend and shows "—" or an empty state when no data exists. Per the user's request the theme is **light**, not the dark theme in the Figma frames. Screenshots are in `figma/`.
- **Gemini reasoning (advisory only)**: `anchorline_app/gemini_advisor.py`. Needs `GEMINI_API_KEY` in `.env` (not set yet; the UI shows "not generated" until it is). Output is stored as `journey.gemini` and displayed; no code path reads it to approve, size or place orders. News text is sent as quoted data, the reply is schema-clamped, only public article text and rule scores are sent, and the key travels in a header. 9 tests, including a prompt-injection test.
- **Cloud (deployed, verified 8 Dec)**: Supabase schema applied (RLS on; a SELECT-only role `anchorline_ro` serves the dashboard; insert/update/delete/truncate/create were each tested and refused). `cloud_sync.py` pushes worker state when `DATABASE_URL` is set. A read-only Vercel app (no POST routes, no worker/broker/Gemini code) reads Supabase through that role. Vercel's free plan cannot protect the production domain, so production serves a 403 stub and the real app runs as a **protected preview deployment** (Vercel sign-in required; verified 302 without login, 200 with). The user declined a dashboard password.
- **GitHub**: local commit is ready and secret-scanned; the push is waiting because the fine-grained token cannot create repositories (403). The user must create an empty private repo `anchorline`.

### Implemented but untested
- Live network paths: `fetch_news`, `fetch_quote`, `trading_days_after` (Alpaca calendar). Never run against the live service in this session; the market is closed and no worker run was performed.
- `AlpacaPaperBroker` against the real paper endpoint (only the mock was exercised).
- Real-time worker restart recovery beyond the SQLite state (open positions are reloaded from the DB; not crash-tested).

### Partially implemented
- Frontend: a plain JavaScript single-page app, not React/TypeScript, and **not based on the Figma design** (Figma returned HTTP 403 / sign-in; no frames were inspected). Tables are generic; no charts.
- Backtesting Lab shows saved results; it does not yet recompute from cached simulations when parameters change.
- Exit logic: stop, target and 3-trading-day deadline only. The multi-factor exit score and partial exits are not live.
- Master Brain PDF is generated from the active config; the UI links to the Excel export but has no PDF button.
- Classifier: unchanged rule-based version (73.8% category / 78.8% sentiment audited).

### Blocked by data
- Revenue, margin and guidance expectations (no free source) so 253 of 256 matrix cells have no history.
- Alpha Vantage earnings estimates cover 25 of 98 symbols (daily quota; resumes each day).
- Historical quotes for real spread modelling.
- News history before 2026-04-29 and multiple publishers.

### Pending
- Daily-bar and macro refresh for live features (features are as of the last downloaded data).
- Second reviewer for classifier labels; sensitivity runs for optimistic/base/adverse costs.
- Figma-faithful UI once an export or access is provided.
- Rotation of the Alpha Vantage key exposed earlier (not confirmed by the user).

## Demonstrated workflow
Verified by the automated tests: article arrives -> classified -> pipeline decision stored with full journey -> duplicate ignored -> missing quote becomes BLOCKED_MISSING_DATA (never zero) -> shadow position opened only when QUALIFIED -> stop / deadline exit -> kill switch on reconciliation mismatch. Mode B never calls the broker.

## Corrected finding
The V1 summary implied zero trades came from negative expected return. The funnel shows the investment matrix removed 89% (3,071 of 3,452) before expected return was tested; separately, only 82 candidates (2.4%) had positive expected return at all (max 0.19%). Both are reported.

## Readiness checklist for 9 Dec initial testing
- [x] Mode B default, kill switch, safety limits unchanged
- [x] Tests pass; credentials excluded from ZIP and scanned
- [ ] Run worker during market hours and confirm live news/quote calls succeed (first real-data check)
- [ ] Rotate the Alpha Vantage key
- [ ] Provide Figma export/access
- [ ] Decide whether to do Mode C engineering test (requires explicit typed arming)
