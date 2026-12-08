# Anchorline: historical data and validation framework

**V2 application (web UI, worker, paper adapter):** see `docs/V2_STATUS_REPORT.md` for startup commands, feature status and the readiness checklist. Schema: `docs/database_schema.sql`.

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
