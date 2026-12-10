"""Scheduled runner state handling: hydrate stand-ins are never pushed back; ids never collide; the runner refuses unsafe situations."""
import json
from datetime import datetime, timezone

from anchorline_app import cloud_sync, hydrate, store

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


class Res:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakePG:
    """Answers the SELECTs hydrate() issues from small in-memory tables."""
    def __init__(self, tables, maxid):
        self.tables, self.maxid = tables, maxid

    def execute(self, sql, args=()):
        sql = " ".join(sql.split())
        if sql.startswith("SELECT COALESCE(MAX(id),0) FROM"):
            return Res([(self.maxid[sql.split()[-1]],)])
        t = sql.split(" FROM ")[1].split()[0]
        return Res(self.tables.get(t, []))


def test_hydrate_sets_sequences_and_only_changed_rows_are_pushed():
    tables = {"engine_state": [("news_cursor", json.dumps("2026-12-10T11:59:00Z"), "x"), ("mode", json.dumps("B"), "x")],
              "news_events": [("NEWS-1-AAPL", "1", "AAPL", "old headline", "s", "u", "p", "2026-12-10T10:00:00+00:00", "A", "B", "positive", 1, 1, 1, 50, "stage1", "REJECTED_LOW_SCORE", "d", 1)],
              "ingestion_log": [(900, "2026-12-10T11:00:00+00:00", "alpaca_news", 1, 5, None)],
              "daily_reports": [("2026-12-09", "2026-12-09T18:30:00+00:00", json.dumps({"final": True}))]}
    base = hydrate.hydrate(FakePG(tables, {"config_versions": 1, "positions": 3, "ingestion_log": 900, "api_errors": 7, "change_log": 5}), now=NOW)
    assert store.state_get("news_cursor") == "2026-12-10T11:59:00Z"
    assert base["ingestion_log"] == 900 and base["positions"] == 3
    # a new log row gets id 901, never an id that already exists in Supabase
    store.ex("INSERT INTO ingestion_log(ts,source,ok,rows,detail) VALUES(?,?,?,?,?)", (store.now(), "alpaca_news", 1, 0, None))
    assert store.q("SELECT MAX(id) m FROM ingestion_log")[0]["m"] == 901
    store.ex("INSERT INTO api_errors(ts,source,message) VALUES(?,?,?)", (store.now(), "x", "y"))
    assert store.q("SELECT MAX(id) m FROM api_errors")[0]["m"] == 8
    d = hydrate.delta("2026-12-10T12:00:00+00:00", base)
    pushed = {t: store.q(f"SELECT 1 FROM {t} WHERE {w}", a) for t, (w, a) in d.items()}
    assert pushed["news_events"] == [] and pushed["daily_reports"] == []          # hydrated stand-ins (headline-only, no journey, no PDF) stay local
    assert len(pushed["ingestion_log"]) == 1 and len(pushed["api_errors"]) == 1      # only this run's rows go up


def test_delta_none_skips_table_in_push(monkeypatch):
    sent = []

    class C:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return self
        def executemany(self, stmt, data): sent.append(stmt.split("(")[0])
        def commit(self): pass
    store.state_set("k", 1)
    out = cloud_sync.push_all(connect=lambda: C(), delta={t: None for t in cloud_sync.TABLES if t != "engine_state"})
    assert out["engine_state"] >= 1 and all(v == 0 for t, v in out.items() if t != "engine_state")


def test_runner_refuses_nonempty_db_and_missing_secret(monkeypatch, tmp_path, capsys):
    from anchorline_app import cloudrun
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cloudrun.main() == 2                                    # no DATABASE_URL secret
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    f = tmp_path / "x.db"
    f.write_bytes(b"data")
    monkeypatch.setenv("ANCHORLINE_DB", str(f))
    assert cloudrun.main() == 2                                    # never reuse an existing database
    assert "NEW empty file" in capsys.readouterr().out


def test_pooler_normalisation():
    from anchorline_app import pg
    u = pg.normalize("postgresql://postgres:p%40ss@db.abcdef.supabase.co:5432/postgres")
    assert "pooler.supabase.com" in u and "postgres.abcdef:" in u and "p%40ss" in u
    assert pg.normalize("postgresql://x:y@aws-0-ap-south-1.pooler.supabase.com:5432/postgres").startswith("postgresql://x:y@aws-0")


def test_watchlist_floors_only_relax_the_shortlist():
    from anchorline_app import decision
    assert decision.watch_ok(70, 55, 48, False)                      # clears all three floors
    assert not decision.watch_ok(70, 55, 46, False)                  # event score below 47
    assert not decision.watch_ok(70, 49, 60, False)                  # company score below 50
    assert not decision.watch_ok(60, 70, 60, False)                  # news score below 65
    assert not decision.watch_ok(80, 80, 80, True)                   # distressed companies never shortlisted
    assert decision.watch_ok(60, 40, 40, False, {"stage2": {"watchlist": {"min_news": 55, "min_company": 35, "min_event": 35}}})
