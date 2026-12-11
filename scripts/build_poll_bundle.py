"""Assemble the Vercel deployment of the cloud poller (separate project from the read-only dashboard).
Usage: python scripts/build_poll_bundle.py <output_dir>      (needs DATABASE_URL: the research pack is read from Supabase, never from the repo)
Contains: engine code, the 19 MB research pack (read-only files), and api/poll.py (authenticated POST -> one pass of anchorline_app.cloudrun)."""
import io
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
out = Path(sys.argv[1])
from dotenv import load_dotenv  # noqa: E402
load_dotenv(ROOT / ".env")
from anchorline_app import pg  # noqa: E402

keep = out / ".vercel"
saved = None
if keep.exists():   # keep the Vercel project link between builds
    saved = ROOT.parent / ".poll_vercel_link_tmp"
    shutil.rmtree(saved, ignore_errors=True)
    shutil.copytree(keep, saved)
if out.exists():
    shutil.rmtree(out)
(out / "api").mkdir(parents=True)
for pkg in ("anchorline", "anchorline_app"):
    (out / pkg).mkdir()
    for f in (ROOT / pkg).glob("*.py"):
        if f.name not in ("api.py", "views.py", "access.py", "package_zip.py", "build_v2_docs.py", "research_v2.py", "chat.py"):
            shutil.copy(f, out / pkg / f.name)
with pg.connect() as c:
    r = c.execute("SELECT data FROM public.research_pack WHERE name='seed'").fetchone()
with tarfile.open(fileobj=io.BytesIO(bytes(r[0])), mode="r:gz") as t:
    t.extractall(out / "data", filter="data")
(out / "api" / "poll.py").write_text('''"""POST /api/poll {mode: poll|ready, scheduled_for}  with  Authorization: Bearer <POLL_SECRET>.  Runs ONE pass in a fresh subprocess (new empty SQLite in /tmp)."""
import hmac
import json
import os
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _run(self):
        secret = os.environ.get("POLL_SECRET", "")
        got = (self.headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if not secret or not hmac.compare_digest(got.encode(), secret.encode()):
            return self._send(401, {"error": "unauthorized"})
        n = int(self.headers.get("content-length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        mode = body.get("mode") if body.get("mode") in ("poll", "ready", "checks", "report", "inbox") else "poll"
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([HERE] + sys.path), WORKER_ID="supabase-cron", RUNNER_KIND="supabase-cron",
                   POLL_TRIGGER=str(self.headers.get("x-trigger") or "manual")[:20], POLL_ID=str(int(time.time())), ANCHORLINE_BUDGET_S="140", ALPACA_DATA_FEED=os.environ.get("ALPACA_DATA_FEED", "iex"),
                   ANCHORLINE_DB=os.path.join(tempfile.gettempdir(), f"anchorline-{time.time_ns()}.db"), PYTHONUNBUFFERED="1")
        cmd = [sys.executable, "-m", "anchorline_app.cloudrun", "--mode", mode]
        if body.get("force") and str(self.headers.get("x-trigger")) == "manual":
            cmd.append("--force")
        if body.get("scheduled_for"):
            cmd += ["--scheduled-for", str(body["scheduled_for"])]
        t0 = time.time()
        try:
            p = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, timeout=270)
            tail = (p.stdout or "").strip().splitlines()[-1:] or [""]
            self._send(200 if p.returncode == 0 else 500, {"exit": p.returncode, "seconds": round(time.time() - t0, 1), "result": tail[0][:600], "stderr_tail": (p.stderr or "")[-300:] if p.returncode else ""})
        except subprocess.TimeoutExpired:
            self._send(504, {"error": "timeout"})

    do_POST = _run
    do_GET = _run
''')
(out / "requirements.txt").write_text("pandas\nnumpy\npyarrow\nrequests\npython-dotenv\npsycopg[binary]\nreportlab\n")
(out / "vercel.json").write_text('{"regions":["bom1"],"functions":{"api/poll.py":{"maxDuration":300}}}\n')
(out / ".vercelignore").write_text(".env\n*.env\n")
if saved:
    shutil.copytree(saved, keep)
    shutil.rmtree(saved, ignore_errors=True)
tot = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
print("bundle ready:", out, "files:", sum(1 for _ in out.rglob("*") if _.is_file()), f"{tot / 1e6:.0f} MB")
