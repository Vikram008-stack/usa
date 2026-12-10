"""Always-on cloud worker guarantees: single active worker (lease), resume from checkpoint without duplicates, report schedule and recovery."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from anchorline_app import daily_report, lease, store
from tests.test_worker import NOW, art, mk


# ---------------------------------------------------------------- lease
class FakePG:
    def __init__(self, row=("me",), fail=False):
        self.row, self.fail, self.sql = row, fail, []

    def __enter__(self):
        if self.fail:
            raise RuntimeError("db down")
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=()):
        self.sql.append(sql)
        return self

    def fetchone(self):
        return self.row

    def commit(self):
        pass


def test_lease_acquired_and_other_holder_idles():
    assert lease.Lease(connect=lambda: FakePG(("me",)), owner="me").acquire() is True
    other = lease.Lease(connect=lambda: FakePG(None), owner="laptop")
    assert other.acquire() is False


def test_idle_worker_touches_nothing():
    w = mk([art()])
    w.lease = lease.Lease(connect=lambda: FakePG(None), owner="laptop")
    out = w.tick()
    assert out["idle"] is True
    assert store.q("SELECT COUNT(*) c FROM news_events")[0]["c"] == 0
    assert store.state_get("news_cursor") is None


def test_outage_never_promotes_and_holder_expires_before_ttl():
    l = lease.Lease(connect=lambda: FakePG(fail=True), owner="x")
    assert l.acquire() is False            # never promoted on an error
    l = lease.Lease(connect=lambda: FakePG(("x",)), owner="x")
    assert l.acquire() is True
    l.connect = lambda: FakePG(fail=True)
    assert l.acquire() is True             # still inside the TTL window
    l.last_ok = time.time() - (lease.TTL_S - 10)
    assert l.acquire() is False            # stops before another worker could legitimately take over


# ---------------------------------------------------------------- checkpoint / restart
def test_restart_resumes_from_checkpoint_without_duplicates():
    news = [art("1"), art("2", "Microsoft announces record buyback", "MSFT")]
    w = mk(news)
    w.tick()
    cursor = store.state_get("news_cursor")
    n_events = store.q("SELECT COUNT(*) c FROM news_events")[0]["c"]
    assert cursor and n_events == 2
    store.reset(store.DB_PATH)                 # simulated process restart: new connection, same database file
    w2 = mk(news)                              # provider re-delivers the same articles after restart
    w2.tick()
    assert store.state_get("news_cursor") == cursor
    assert store.q("SELECT COUNT(*) c FROM news_events")[0]["c"] == n_events
    assert store.q("SELECT COUNT(*) c FROM positions WHERE client_order_id IS NOT NULL GROUP BY client_order_id HAVING COUNT(*)>1") == []


def test_heartbeat_reports_poll_sync_and_next_report():
    w = mk([])
    w.tick()
    hb = json.loads(store.q("SELECT detail FROM worker_heartbeat")[0]["detail"])
    assert hb["last_poll_ok"] is True and hb["last_poll_at"] and hb["next_report_ist"]
    assert store.state_get("last_poll")["articles"] == 0      # a poll with zero new articles is a valid completed poll


# ---------------------------------------------------------------- report schedule
def test_next_report_time_is_2350_ist():
    ist = daily_report.IST
    t = daily_report.next_report_time(datetime(2026, 12, 10, 12, 0, tzinfo=ist))
    assert (t.hour, t.minute, t.day) == (23, 50, 10)
    t = daily_report.next_report_time(datetime(2026, 12, 10, 23, 51, tzinfo=ist))
    assert t.day == 11


def test_missing_past_day_report_generated_once_on_recovery():
    ist = daily_report.IST
    today = datetime.now(ist).date()
    y = today - timedelta(days=1)
    t = datetime(y.year, y.month, y.day, 10, 0, tzinfo=ist).astimezone(timezone.utc).isoformat()
    store.ex("INSERT INTO news_events(event_id,symbol,headline,received_at,stage,status,decision) VALUES('E1','AAPL','h',?,'stage1','REJECTED_LOW_SCORE','x')", (t,))
    first = daily_report.maybe_run(force=True)
    assert y.isoformat() in first
    assert daily_report.maybe_run(force=True) == []           # second recovery pass makes nothing: no duplicate report
    assert store.q("SELECT COUNT(*) c FROM daily_reports WHERE day=?", (y.isoformat(),))[0]["c"] == 1
    assert json.loads(store.q("SELECT summary FROM daily_reports WHERE day=?", (y.isoformat(),))[0]["summary"])["final"] is True
