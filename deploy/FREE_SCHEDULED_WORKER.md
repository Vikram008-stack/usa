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
