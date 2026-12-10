"""Private research pack (the 19 MB of files the worker reads) stored in the Supabase table public.research_pack (RLS on, no policy: readable only
with the worker's DATABASE_URL, never through the public API). The scheduled runner restores it from the GitHub Actions cache; only a cache miss
downloads it from Supabase (a few MB of egress, rarely).

  python -m anchorline_app.pack upload <seed.tar.gz>   # once, from the laptop
  python -m anchorline_app.pack sha                    # prints the pack's sha256 (cache key); needs DATABASE_URL
  python -m anchorline_app.pack ensure                 # make sure data/ has the files, downloading if needed"""
import hashlib
import io
import sys
import tarfile
from pathlib import Path

from . import pg

ROOT = Path(__file__).resolve().parent.parent
NAME = "seed"
REQUIRED = ["master/01_stock_universe.csv", "master/02_historical_daily_prices.parquet", "master/06_company_fundamentals.parquet", "master/09_macro_market_data.csv",
            "master/B_identity_audit.csv", "master/_sim_matrix.parquet", "master/_cands_features.parquet", "master/05_classified_news.parquet"]
DDL = ["CREATE TABLE IF NOT EXISTS public.research_pack(name text PRIMARY KEY, sha256 text NOT NULL, size_bytes integer NOT NULL, uploaded_at timestamptz NOT NULL DEFAULT now(), data bytea NOT NULL)",
       "ALTER TABLE public.research_pack ENABLE ROW LEVEL SECURITY"]


def present(data_dir: Path) -> bool:
    return all((data_dir / f).exists() for f in REQUIRED) and len(list((data_dir / "raw" / "edgar").glob("*_subs.json"))) >= 90


def upload(path: Path):
    b = path.read_bytes()
    with pg.connect() as c:
        for s in DDL:
            c.execute(s)
        c.execute("INSERT INTO public.research_pack(name,sha256,size_bytes,data) VALUES(%s,%s,%s,%s) ON CONFLICT(name) DO UPDATE SET sha256=EXCLUDED.sha256,"
                  "size_bytes=EXCLUDED.size_bytes,data=EXCLUDED.data,uploaded_at=now()", (NAME, hashlib.sha256(b).hexdigest(), len(b), b))
        c.commit()
    print(f"uploaded {len(b) / 1e6:.1f} MB sha256={hashlib.sha256(b).hexdigest()[:16]}")


def remote_sha() -> str:
    with pg.connect() as c:
        r = c.execute("SELECT sha256 FROM public.research_pack WHERE name=%s", (NAME,)).fetchone()
    if not r:
        raise SystemExit("research pack not uploaded")
    return r[0]


def ensure(data_dir: Path = ROOT / "data"):
    if present(data_dir):
        print("research pack present (cache hit)")
        return
    with pg.connect() as c:
        r = c.execute("SELECT sha256, data FROM public.research_pack WHERE name=%s", (NAME,)).fetchone()
    if not r:
        raise SystemExit("research pack not uploaded")
    b = bytes(r[1])
    if hashlib.sha256(b).hexdigest() != r[0]:
        raise SystemExit("research pack checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(b), mode="r:gz") as t:
        for m in t.getmembers():
            if m.name.startswith(("/", "..")) or ".." in Path(m.name).parts or m.issym() or m.islnk():
                raise SystemExit("unsafe path in pack")
        t.extractall(data_dir, filter="data")
    if not present(data_dir):
        raise SystemExit("research pack incomplete after extraction")
    print(f"research pack downloaded and verified ({len(b) / 1e6:.1f} MB)")


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "upload":
        upload(Path(sys.argv[2]))
    elif cmd == "sha":
        print(remote_sha())
    elif cmd == "ensure":
        ensure()
    else:
        sys.exit(__doc__)
