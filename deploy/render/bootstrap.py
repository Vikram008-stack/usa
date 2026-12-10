"""Container entrypoint (standard library only).

1. Links /app/data -> the persistent disk so the existing code finds data/app.db and data/master unchanged.
2. Waits until the seed pack (research files) and the verified production database have been uploaded once (scp to /data/incoming).
   It NEVER creates an empty database on its own: a fresh DB would fork production state (lost cursor, duplicate events).
3. Verifies SHA-256 and SQLite integrity before accepting either file, then starts the worker.
Re-runs on every restart are a no-op after the first successful install."""
import hashlib
import os
import sqlite3
import sys
import tarfile
import time
from pathlib import Path

DATA = Path(os.getenv("ANCHORLINE_DATA_DIR", "/data/anchorline"))
INCOMING = DATA.parent / "incoming"
APP = Path(__file__).resolve().parent


def log(msg):
    print(f"[bootstrap] {msg}", flush=True)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verified(p: Path) -> bool:
    sidecar = p.with_name(p.name + ".sha256")
    return p.exists() and sidecar.exists() and sidecar.read_text().split()[0].lower() == sha256(p)


def install_seed():
    pack = INCOMING / "seed.tar.gz"
    if not verified(pack):
        return False
    with tarfile.open(pack) as t:
        for m in t.getmembers():   # refuse path traversal and links
            if m.name.startswith(("/", "..")) or ".." in Path(m.name).parts or m.issym() or m.islnk():
                raise SystemExit(f"unsafe path in seed pack: {m.name}")
        t.extractall(DATA, filter="data")
    (DATA / ".seed_ok").write_text(sha256(pack))
    pack.unlink()
    (INCOMING / "seed.tar.gz.sha256").unlink()
    log("seed pack installed")
    return True


def install_db():
    src = INCOMING / "app.db"
    if not verified(src):
        return False
    c = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    ok = c.execute("PRAGMA integrity_check").fetchone()[0]
    n = c.execute("SELECT COUNT(*) FROM news_events").fetchone()[0]
    c.close()
    if ok != "ok":
        raise SystemExit(f"database failed integrity_check: {ok}")
    os.replace(src, DATA / "app.db")
    (DATA / ".db_ok").write_text(f"{n} news_events")
    (INCOMING / "app.db.sha256").unlink()
    log(f"production database installed ({n} news events)")
    return True


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    INCOMING.mkdir(parents=True, exist_ok=True)
    link = APP / "data"
    if not link.exists() and not link.is_symlink():
        link.symlink_to(DATA, target_is_directory=True)
    waited = 0
    while True:
        if not (DATA / ".seed_ok").exists():
            install_seed()
        if not (DATA / ".db_ok").exists():
            if os.getenv("ALLOW_FRESH_DB") == "1":
                (DATA / ".db_ok").write_text("fresh")
            else:
                install_db()
        if (DATA / ".seed_ok").exists() and (DATA / ".db_ok").exists():
            break
        if waited % 60 == 0:
            log(f"waiting for upload to {INCOMING}: seed={(DATA / '.seed_ok').exists()} db={(DATA / '.db_ok').exists()}")
        time.sleep(5)
        waited += 5
    for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "DATABASE_URL"):
        if not os.getenv(k):
            log(f"missing required secret {k}")   # name only, never a value
            sys.exit(2)
    log("starting worker")
    os.chdir(APP)
    os.execvp(sys.executable, [sys.executable, "-m", "anchorline_app.worker"])


if __name__ == "__main__":
    main()
