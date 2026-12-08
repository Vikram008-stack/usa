import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Tests must NEVER reach real services. anchorline.common calls load_dotenv() on import, which does not override variables that already
# exist (even empty ones), so pre-seeding these blanks keeps real credentials/DB URLs out of the test process.
for _k in ("DATABASE_URL", "ANCHORLINE_PG_URL", "GEMINI_API_KEY", "GEMINI_MODEL", "GH_TOKEN", "ALPHAVANTAGE_API_KEY", "FRED_API_KEY"):
    os.environ[_k] = ""
os.environ["ANCHORLINE_DB"] = str(Path(os.environ.get("TEMP", ".")) / "anchorline_pytest_default.db")
os.environ.setdefault("ALPACA_API_KEY", "test-key")
os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"] = "test-key", "test-secret"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    from anchorline_app import store
    store.reset(tmp_path / "test.db")
    yield
    store.reset()
