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
for f in ("api.py", "store.py", "brain.py", "safety.py", "execution.py", "fin_matrix.py"):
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
(out / "api" / "index.py").write_text(
    "import os, sys\nsys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))\nos.environ['ANCHORLINE_READONLY'] = '1'\nfrom anchorline_app.api import app  # noqa: E402,F401\n")
(out / "requirements.txt").write_text("fastapi\npsycopg[binary]\npandas\nnumpy\nopenpyxl\nrequests\npython-dotenv\n")
(out / "vercel.json").write_text('{"rewrites":[{"source":"/(.*)","destination":"/api/index"}]}\n')
(out / ".vercelignore").write_text(".env\n*.env\n")
print("bundle ready:", out, "files:", sum(1 for _ in out.rglob("*") if _.is_file()))
