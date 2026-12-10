"""Builds seed.tar.gz: the ONLY research files the live worker reads (identified by running the worker offline against a sandbox that contained just these).
Writes seed.tar.gz.sha256 next to it. Usage: python scripts/make_seed_pack.py <outdir>"""
import hashlib
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MASTER = ["01_stock_universe.csv", "02_historical_daily_prices.parquet", "06_company_fundamentals.parquet", "09_macro_market_data.csv", "05_classified_news.parquet",
          "B_identity_audit.csv", "_sim_matrix.parquet", "_cands_features.parquet"]


def files():
    out = [(ROOT / "data" / "master" / m, f"master/{m}") for m in MASTER]
    out += [(p, f"raw/edgar/{p.name}") for p in sorted((ROOT / "data" / "raw" / "edgar").glob("*_subs.json"))]
    return out


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "seed.tar.gz"
    miss = [str(s) for s, _ in files() if not s.exists()]
    if miss:
        sys.exit("missing: " + ", ".join(miss))
    with tarfile.open(dest, "w:gz") as t:
        for src, arc in files():
            t.add(src, arcname=arc)
    d = hashlib.sha256(dest.read_bytes()).hexdigest()
    Path(str(dest) + ".sha256").write_text(f"{d}  seed.tar.gz\n")
    print(f"{dest} {dest.stat().st_size / 1e6:.1f} MB sha256={d[:16]}…, {len(files())} files")


if __name__ == "__main__":
    main()
