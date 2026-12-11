# PRIMARY TRIGGER (since 2026-12-11): Supabase pg_cron -> Vercel poll function  (GitHub Actions = manual recovery only)

GitHub's scheduler proved unreliable for this repository (one scheduled run arrived ~13 hours late, none on the first market morning), so the recurring trigger moved
inside the Supabase Free project:

- `supabase/poll_schedule.sql`: pg_cron job `anchorline-poll` (every 10 min, 12:00-21:59 UTC, Mon-Fri), `anchorline-ready` (08:45 ET readiness), weekly log cleanup. pg_net makes the authenticated HTTPS call; the bearer secret is in Supabase Vault.
- `api/poll.py` on the free Vercel project `anchorline-poll` (build: `python scripts/build_poll_bundle.py %TEMP%\anchorline-poll`, then `vercel deploy --prod`). It checks the bearer secret in constant time and runs ONE pass of `python -m anchorline_app.cloudrun --mode poll|ready` in a subprocess with a fresh /tmp SQLite. Env on that project: DATABASE_URL, ALPACA keys (paper, never used for orders in Mode B), GEMINI_API_KEY, POLL_SECRET.
- `anchorline_app/mktcal.py`: NYSE calendar. Windows: readiness 08:30-09:30 ET, ingest 09:00-16:30 ET (early close days: close+30 min), trading 09:30-close. Health, news ingestion and position monitoring use the ingest window; simulated entries only the trading window (events outside it are stored with execution.allowed=false and the reason).
- `public.cloud_polls` records every call (scheduled slot, start, end, gate decision, result). The dashboard reads it: "Last successful cloud poll", "Next poll due", "Overdue" (a slot is missed by more than 180 s), late polls today, readiness, and "market-open startup verified" (only after a pg_cron poll within 15 minutes of the 09:30 ET open).
- A single poll processes articles for at most 140 s (`ANCHORLINE_BUDGET_S`); the rest are taken by the next poll (the checkpoint only advances over processed articles).
- Free-tier fit: ~46 polls/day x ~22 days ~ 1,000 invocations/month (Vercel Hobby allows far more), typical poll 2-5 s, a catch-up poll up to ~140 s; Supabase egress well under the 5 GB/month limit because only deltas are read/written.
- GitHub Actions workflow `anchorline-worker` stays as a manual "Run workflow" recovery path. It shares the same lease, so it can never run at the same time as a scheduled poll.

---
# ANCHORLINE free scheduled worker (GitHub Actions, no card, no spending)

Workflow: `.github/workflows/anchorline-worker.yml`, runner: `python -m anchorline_app.cloudrun`.

## What it does each run (every 10 minutes, UTC cron `7-59/10 * * * *`)
1. Takes the single-worker lease in Supabase (15 min TTL) and marks the cloud runner primary (a laptop worker then stays idle).
2. Restores state from Supabase into a fresh SQLite file (checkpoint = `engine_state.news_cursor`).
3. Polls Alpaca news once, runs the five-stage engine, monitors simulated positions, applies the kill switch, builds the daily reports (including recovery of any missed day).
4. Pushes only the rows it created or changed, in one transaction, then exits. Live Shadow (mode B) only; the broker is never contacted.

## Secrets (repo Settings > Secrets and variables > Actions)
`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `DATABASE_URL` (the same value as in the local `.env`; the code switches the IPv6-only direct host to the free IPv4 pooler), `GEMINI_API_KEY` (optional advisor).

## Expected monthly usage (estimates, verify on the Actions and Supabase usage pages)
* Runs: 144/day, about 4,320/month, about 2 minutes each (about 1 minute setup with cached pip wheels, 15 to 120 seconds of engine work) = about 8,600 runner-minutes. GitHub-hosted standard runners are free for public repositories.
* Supabase egress: about 0.12 MB per run for state, about 0.5 GB/month (free quota 5 GB). The 18.6 MB research pack comes from the Actions cache; a cache miss downloads it once from Supabase.
* Actions cache: about 55 MB of the 10 GB limit.

## Limits you must know (GitHub docs)
* Minimum schedule interval is 5 minutes; runs can be delayed (especially at the start of an hour) and some may be dropped under high load.
* Scheduled workflows in a public repository are disabled after 60 days without repository activity. A commit every month or two keeps it alive; the dashboard's Worker health card turns red if runs stop.
* GitHub's terms say Actions is for building, testing and deploying a repository's software and warn against serverless use and disproportionate load. A 10-minute poll is a gray area, not an explicit permission; this is why the interval is not 5 minutes. Excessive use can lead to restricted access.
