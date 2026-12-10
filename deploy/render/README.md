# ANCHORLINE worker on Render (always-on)

Prepared files: `render.yaml` (repo root), `deploy/render/Dockerfile`, `deploy/render/bootstrap.py`, `requirements-worker.txt`, `scripts/backup_db.py`, `scripts/make_seed_pack.py`.

Estimate (render.com/pricing, fetched 2026-12-10): worker 0.5 CPU / 512 MB $7.00 per month + 1 GB disk $0.25 per month = **$7.25 per month** (Hobby workspace $0 + compute).
Measured peak memory of the worker on the real code and data: ~370 MB, so 512 MB fits with little headroom. If Render reports out-of-memory restarts, move to 1 CPU / 2 GB at $25 per month ($25.25 total).

State lives on the disk at `/data` (database `/data/anchorline/app.db`, research files `/data/anchorline/master`, `/data/anchorline/raw/edgar`).
The worker does not start until both the seed pack and the verified database are uploaded; it never creates an empty database.
Only one worker may be active: a lease row in Supabase makes any second worker idle.
