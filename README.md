# ANCHORLINE

News-driven US-equity decision system: news classification, investment analysis, risk analysis, buy and sizing, exit management.
**Paper / shadow only. Real-money execution is permanently disabled in code.**

## What is here
- `anchorline/` : V1 research pipeline (data download, rule-based classifier, event simulator, validation). Result: the full engine placed **0 trades**; no profitable configuration was validated, and this is reported as found.
- `anchorline_app/` : V2 application: live worker, deterministic safety engine, versioned rules ("Master Brain"), paper-only Alpaca adapter, Gemini advisory layer, FastAPI backend and an 11-page web dashboard.
- `tests/` : 101 automated tests (mocked broker, no network). `python -m pytest tests -q`
- `docs/V2_STATUS_REPORT.md` : feature-by-feature status (implemented and tested / untested / partial / blocked / pending), known limitations, readiness checklist.
- `reports/` : Master Brain PDF, rubric workbook, methodology and data-quality reports. `supabase/schema.sql` : database schema.

## How decisions are made (rubrics)
The Rubrics page of the dashboard (and `reports/ANCHORLINE_Master_Brain_V2.pdf`) shows every weight, band and matrix in plain language. Stages: news score (credibility, significance, relevance, confirmation, freshness) -> investment score (company quality x event strength, plus what happened after similar past events) -> risk class -> buy score and sizing -> exit rules. Fixed safety limits (10% single stock, 25% sector, 0.2% risk per trade, 1% aggregate risk, 2% daily loss, 5% drawdown, 10 positions, $10M ADV, 0.5% spread, $5 price, 3-day max hold) cannot be changed by any rule or by the LLM.

## Safety design
- Gemini is **advisory only**: its text is shown, never read by any order path. News text is treated as untrusted data.
- Orders can only leave through one gate (`execution.may_submit`) that enforces the mode and the safety engine; modes A/B never send orders; mode D is blocked until a validated, approved strategy exists.
- Credentials live in `.env` (git-ignored) and are never returned by the API. The public dashboard uses a database role that can only read.

## Run the app
```
pip install -r requirements.txt
python -m anchorline_app.worker
python -m uvicorn anchorline_app.api:app --host 127.0.0.1 --port 8710
```
Open http://127.0.0.1:8710. Supabase sync is on when `DATABASE_URL` is set; Gemini is on when `GEMINI_API_KEY` is set.

## Honest limitations
Live Alpaca news/quote code paths have had little real-world exposure; the Alpaca paper broker was tested only against a mock; news history is about 7 months from one publisher; earnings estimates cover 25 of 98 symbols; only the EPS slice of the 256-combination financial-results matrix has history. See the status report.

---
## V1 setup and reproduction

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
