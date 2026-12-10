"""Safe SQLite backup including every committed transaction still sitting in the WAL (SQLite online-backup API, not a file copy).
Usage: python scripts/backup_db.py <dest.db> [--source data/app.db]
Verifies: PRAGMA integrity_check, per-table row counts equal to the source's at the same moment, sha256 sidecar written. Prints no secrets."""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

TABLES = ["news_events", "positions", "orders", "daily_reports", "engine_state", "change_log", "config_versions", "ingestion_log", "api_errors", "worker_heartbeat"]


def counts(c):
    return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dest")
    ap.add_argument("--source", default=str(Path(__file__).resolve().parent.parent / "data" / "app.db"))
    a = ap.parse_args()
    dest = Path(a.dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        sys.exit(f"refusing to overwrite {dest}")
    src = sqlite3.connect(f"file:{a.source}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)                       # consistent snapshot; WAL content included
    before = counts(src)
    src.close()
    dst.execute("PRAGMA journal_mode=DELETE")  # single self-contained file, no -wal/-shm
    ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    after = counts(dst)
    state = {k: dst.execute("SELECT value FROM engine_state WHERE key=?", (k,)).fetchone() for k in ("news_cursor", "mode", "kill_switch")}
    dst.close()
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    Path(str(dest) + ".sha256").write_text(f"{digest}  {dest.name}\n")
    res = {"dest": str(dest), "bytes": dest.stat().st_size, "integrity_check": ok, "sha256": digest, "rows_source": before, "rows_backup": after,
           "rows_match": before == after, "news_cursor": json.loads(state["news_cursor"][0]) if state["news_cursor"] else None}
    print(json.dumps(res, indent=1))
    if ok != "ok" or before != after:
        sys.exit("BACKUP VERIFICATION FAILED")


if __name__ == "__main__":
    main()
