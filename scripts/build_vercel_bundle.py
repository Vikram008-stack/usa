"""Assemble the read-only Vercel deployment folder (code + small research snapshots only; no .env, no big data, no worker, no broker, no gemini).
Usage: python scripts/build_vercel_bundle.py <output_dir>"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
out = Path(sys.argv[1])
if out.exists():
    shutil.rmtree(out)
(out / "api").mkdir(parents=True)
(out / "anchorline").mkdir()
(out / "anchorline_app").mkdir()
for f in ("api.py", "store.py", "brain.py", "safety.py", "execution.py", "fin_matrix.py", "chat.py", "prices.py", "views.py", "access.py", "mktcal.py", "pg.py", "views2.py", "connections.py", "watch.py"):
    shutil.copy(ROOT / "anchorline_app" / f, out / "anchorline_app" / f)
(out / "anchorline_app" / "__init__.py").write_text("")
shutil.copytree(ROOT / "anchorline_app" / "static", out / "anchorline_app" / "static")
(out / "anchorline" / "__init__.py").write_text("")
shutil.copy(ROOT / "anchorline" / "common.py", out / "anchorline" / "common.py")
(out / "data" / "master").mkdir(parents=True)
(out / "data" / "raw").mkdir(parents=True)
(out / "data" / "raw" / ".keep").write_text("")
for f in ("zero_trade_funnel.json", "_run_meta.json", "16_strategy_comparison.csv", "17_rubric_validation.csv", "_split_performance.csv", "_weight_search.csv",
          "20_data_availability_report.csv", "A_financial_results_256_matrix.csv"):
    shutil.copy(ROOT / "data" / "master" / f, out / "data" / "master" / f)
(out / "reports").mkdir()
shutil.copy(ROOT / "reports" / "Anchorline_rubrics_and_matrices.xlsx", out / "reports" / "Anchorline_rubrics_and_matrices.xlsx")
(out / "api" / "index.py").write_text('''import os, sys
from urllib.parse import parse_qsl, urlencode
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ["ANCHORLINE_READONLY"] = "1"
from anchorline_app.api import app as _app  # noqa: E402


async def app(scope, receive, send):
    """Vercel rewrites every URL to /api/index and passes the real path as ?__p=<path>; restore it before routing."""
    if scope["type"] == "http":
        qs = parse_qsl(scope.get("query_string", b"").decode(), keep_blank_values=True)
        p = next((v for k, v in qs if k == "__p"), None)
        if p is not None:
            path = "/" + p.lstrip("/")
            scope = dict(scope, path=path, raw_path=path.encode(), query_string=urlencode([(k, v) for k, v in qs if k != "__p"]).encode())
    await _app(scope, receive, send)
''')
(out / "requirements.txt").write_text("fastapi\npsycopg[binary]\npandas\nnumpy\nopenpyxl\nrequests\npython-dotenv\n")
(out / "vercel.json").write_text('{"regions":["bom1"],"rewrites":[{"source":"/(.*)","destination":"/api/index?__p=$1"}]}\n')
(out / ".vercelignore").write_text(".env\n*.env\n")
print("bundle ready:", out, "files:", sum(1 for _ in out.rglob("*") if _.is_file()))
