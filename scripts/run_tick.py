"""Run ONE live worker tick (Mode B shadow by default) and sync to Supabase. Usage: python scripts/run_tick.py [lookback_hours]
First run only: sets the news cursor back so recent real articles are processed. Never submits broker orders (mode gate)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
from anchorline_app import brain, decision, execution, gemini_advisor, store, worker  # noqa: E402

hours = float(sys.argv[1]) if len(sys.argv) > 1 else 0
brain.ensure_initialised()
assert execution.get_mode() == "B", "this helper only runs in Mode B (shadow)"
if hours and not store.state_get("news_cursor"):
    store.state_set("news_cursor", (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat())
uni = list(decision.DATA.universe().symbol)
w = worker.Worker(uni, advisor=gemini_advisor.advise if gemini_advisor.enabled() else None)
print("tick:", w.tick())
print("events by status:", store.q("SELECT status, COUNT(*) n FROM news_events GROUP BY status"))
print("errors:", [(e["source"], e["message"]) for e in store.q("SELECT source, message FROM api_errors ORDER BY id DESC LIMIT 5")])
