"""Single-active-worker lease kept in Supabase (table worker_lease, one row).

Only the lease holder may process news / manage positions / build reports. A second worker (for example the laptop one after the cloud worker
took over) sees the lease is held and idles, so the same event, position or report can never be produced twice by two machines.
The lease is renewed every tick (30 s) and expires after TTL_S, so a crashed worker is replaced automatically.
Without DATABASE_URL (pure local development) there is no lease and the worker always runs."""
import os
import socket
import time

TTL_S = 150
DDL = ["CREATE TABLE IF NOT EXISTS worker_lease(id integer PRIMARY KEY CHECK(id=1), owner text NOT NULL, host text, acquired_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL)",
       "ALTER TABLE worker_lease ENABLE ROW LEVEL SECURITY"]
UPSERT = ("INSERT INTO worker_lease(id,owner,host,expires_at) VALUES (1,%s,%s,now()+make_interval(secs=>%s)) "
          "ON CONFLICT (id) DO UPDATE SET owner=EXCLUDED.owner, host=EXCLUDED.host, expires_at=EXCLUDED.expires_at, "
          "acquired_at=CASE WHEN worker_lease.owner=EXCLUDED.owner THEN worker_lease.acquired_at ELSE now() END "
          "WHERE worker_lease.owner=EXCLUDED.owner OR worker_lease.expires_at < now() RETURNING owner")


def owner_id() -> str:
    return os.getenv("WORKER_ID") or f"{socket.gethostname()}"


def enabled() -> bool:
    return bool(os.getenv("DATABASE_URL")) and os.getenv("ANCHORLINE_NO_LEASE") != "1"


class Lease:
    def __init__(self, connect=None, owner=None, ttl=TTL_S, kind="local"):
        self.ttl, self.kind = ttl, kind
        self.connect, self.owner, self.held, self.ready, self.last_error, self.last_ok = connect, owner or owner_id(), False, False, None, 0.0

    def _conn(self):
        if self.connect:
            return self.connect()
        from . import pg
        return pg.connect()

    def acquire(self) -> bool:
        """True when this process holds the lease after the call. Never raises. On a database outage a holder keeps running until its last
        renewal would have expired (it cannot be replaced earlier), anyone else stays idle."""
        if not enabled() and not self.connect:
            self.held = True
            return True
        try:
            with self._conn() as pg:
                if not self.ready:
                    for s in DDL:
                        pg.execute(s)
                    self.ready = True
                row = pg.execute(UPSERT, (self.owner, socket.gethostname(), self.ttl)).fetchone()
                if row and self.kind == "local" and not self.connect:
                    # the scheduled cloud runner marks itself primary; a local worker must then stay idle even if the lease row has expired between runs
                    p = pg.execute("SELECT value FROM engine_state WHERE key='primary_runner'").fetchone()
                    if p and str(p[0]).strip('"') not in ("", "local"):
                        pg.execute("UPDATE worker_lease SET expires_at=now() WHERE id=1 AND owner=%s", (self.owner,))
                        row = None
                        self.last_error = "primary_runner_is_cloud"
                pg.commit()
            self.held, self.last_ok = bool(row), time.time()
            self.last_error = None if row else (self.last_error if self.last_error == "primary_runner_is_cloud" else None)
        except Exception as e:  # no provider text in logs
            self.last_error = type(e).__name__
            # a holder keeps going only while its last successful renewal is still safely inside the TTL; nobody promotes itself on an error
            if self.held and time.time() - self.last_ok > self.ttl - 30:
                self.held = False
        return self.held

    def release(self):
        if not self.held or (not enabled() and not self.connect):
            return
        try:
            with self._conn() as pg:
                pg.execute("UPDATE worker_lease SET expires_at=now() WHERE id=1 AND owner=%s", (self.owner,))
                pg.commit()
        except Exception:
            pass
        self.held = False
