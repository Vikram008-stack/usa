import json

from anchorline_app import brain, cloud_sync, store


class FakeCur:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def executemany(self, stmt, data):
        self.log.append((stmt, data))


class FakePg:
    def __init__(self):
        self.log = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return FakeCur(self.log)

    def commit(self):
        self.log.append("commit")


def test_push_sends_values_not_column_names_and_is_an_upsert():
    brain.ensure_initialised()
    store.ex("INSERT INTO news_events(event_id,symbol,status,journey) VALUES('E1','AAPL','QUALIFIED',?)", (json.dumps({"a": 1}),))
    pg = FakePg()
    out = cloud_sync.push_all(connect=lambda: pg)
    assert out["news_events"] == 1 and out["config_versions"] == 1
    stmts = {s.split("INSERT INTO ")[1].split("(")[0]: (s, d) for s, d in [x for x in pg.log if x != "commit"]}
    s, d = stmts["news_events"]
    assert "ON CONFLICT(event_id) DO UPDATE" in s and "%s::jsonb" in s
    assert d[0][0] == "E1" and "event_id" not in d[0]
    assert pg.log[-1] == "commit"


def test_try_push_never_raises_and_logs_no_message(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:SECRETPW@h/db")
    monkeypatch.setattr(cloud_sync, "push_all", lambda: (_ for _ in ()).throw(RuntimeError("could not connect with SECRETPW")))
    assert cloud_sync.try_push() is None
    assert all("SECRETPW" not in (e["message"] or "") for e in store.q("SELECT message FROM api_errors"))


def test_disabled_without_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cloud_sync.try_push() is None
