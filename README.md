# Anchorline Capital — The News-Driven Pilot

Autonomous, news-driven stock-trading agent for the 14–18 Dec 2026 pilot. **Alpaca paper account only** ($100k practice money).
Next.js (TypeScript) on Vercel · Supabase Postgres (schema `pilot`) · Alpaca paper API · Gemini (structured JSON) · Resend (email).

## One cycle (every 15 minutes)
1. Read Karthik's inbox → 2. broker check (account, positions, clock) → 3. news scan (max once/hour, around the clock)
→ 4. AI judges each new item (stock, bullish/bearish, confidence, importance, one-sentence reason quoting the article)
→ 5. manage open positions (stop/target/3-day limit/adverse news/cap/final day) → 6. decide new buys (market hours only, all checks in code)
→ 7. record everything → 8. equity snapshot → 9. daily report when due.

Scheduler: **GitHub Actions** (`*/15`, `docs/cycle.yml.txt` (copy to `.github/workflows/cycle.yml` via the GitHub web UI)) + **Vercel Cron** (daily safety net) + a Supabase `pg_cron` backup. Every run takes a lease lock (`pilot.locks`) and all orders use deterministic `client_order_id`s, so repeated or overlapping runs never double-buy or double-sell.

## Fixed rules (code: `lib/config.ts`, `lib/engine.ts`, `lib/alpaca.ts`)
- Paper endpoint hard-coded; any other broker URL is refused.
- ≤ 10% of portfolio in one stock (size ~8%, scaled by confidence, source tier, publisher trust; positions over 10% are sold).
- Every position sold within 3 trading days; everything sold from 15:00 ET on Fri 18 Dec (retried each run); no buys on the final day.
- ~5% cash buffer, no leverage/margin (only cash is spent), long only.
- Every trade has a written reason + a news link that is opened before the buy; dead/missing link = no trade.
- Quality over quantity: no trade is made to reach a count.
- Anything that tries to break a rule (news, email, AI output) is refused and logged.

## News and trust
Sources: Alpaca news, SEC EDGAR 8-K, PR Newswire, FDA press releases, Federal Reserve (context only, never trades).
Publishers are tiered by the **actual link domain** (not the label): Tier 1 primary sources, Tier 2 financial press, Tier 3 aggregators (need a second, more reliable outlet within 24h), everything else stored but never traded. Items older than 18h, duplicates and round-ups are dropped; universe is a liquid approved list priced above $5.
Each publisher has a trust score (neutral 0.5) updated while trades are open and finalised on close; it ranks signals, scales size slightly and blocks publishers with a poor record after several trades.

## Safeguards against bad input
All text is cleaned (HTML, hidden characters) and scanned for instruction-like phrases; flagged items are stored, logged, never analysed or traded. Text goes to the AI only inside marked data blocks, the AI can only propose, and every signal must quote a phrase that really appears in the article. Sizing, limits and sender checks are code.

## Email from Karthik
Only `squad_1@pg27.mesaschool.co` (plus authentication results when present). Gemini classifies rule change / question / unsafe / noise; valid changes are clamped to the fixed rules, saved as a numbered rules version, applied at once and confirmed by reply (what changed, what was limited, what was refused). Instruction-like text → no change and a request for a plain resend. "Stop trading" pauses buys only; positions are still managed and sold.

## Reports, cost, reliability
Daily report ~7:30 ET (6:00 pm IST) once per day, plus a final wrap-up after the 18 Dec close; quiet days still send with the reason. AI token cost is logged per call and shown per day; calls are capped per day; models fall back (`gemini-3.5-flash-lite` → `3.1-flash-lite` → `3.6-flash`). Every source fails independently; errors are logged internally, never shown on dashboards.

## Dashboards (no login, test build)
`/karthik` (full detail) · `/family` (family 1 of 14, pro-rata) · `/anand` (summary) · `/stock/SYMBOL` · `/trade/ID`. Live prices refresh every 5s; lists paginate 6 rows.

## Configuration (environment variables only)
`DATABASE_URL`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `GEMINI_API_KEY`, `SEC_USER_AGENT`, `RESEND_API_KEY`, `MAIL_FROM`, `RESEND_WEBHOOK_SECRET` (optional), `CRON_SECRET`, `DASHBOARD_URL`. Inbound mail webhook: `POST /api/inbound`.
