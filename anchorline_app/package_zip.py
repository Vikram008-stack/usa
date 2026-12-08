"""Build the V2 ZIP (no .env, no app.db) and scan every packaged file for the actual secret values in .env. Prints counts only."""
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTZ = ROOT / "Anchorline_V2_package.zip"
INCLUDE = ["anchorline", "anchorline_app", "tests", "docs", "reports", "data/master"]
FILES = ["README.md", "requirements.txt", ".env.example", ".gitignore"]
SKIP = re.compile(r"(__pycache__|\.pytest_cache|\.pyc$|(^|/)\.env$|app\.db|\.db-(wal|shm)$)")


def secrets():
    vals = []
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if len(v) >= 8 and k.strip() != "SEC_USER_AGENT":
                vals.append(v.encode())
    return vals


def main():
    sec = secrets()
    n, hits = 0, []
    with zipfile.ZipFile(OUTZ, "w", zipfile.ZIP_DEFLATED) as z:
        paths = [ROOT / f for f in FILES] + [p for d in INCLUDE for p in (ROOT / d).rglob("*") if p.is_file()]
        for p in paths:
            rel = p.relative_to(ROOT).as_posix()
            if SKIP.search(rel) or not p.exists():
                continue
            b = p.read_bytes()
            if any(s in b for s in sec):
                hits.append(rel)
                continue  # never package a file containing a secret
            z.write(p, rel)
            n += 1
    print(f"files packaged: {n}; secret values checked: {len(sec)}; files withheld for containing a secret: {len(hits)}")
    for h in hits:
        print("WITHHELD:", h)


if __name__ == "__main__":
    main()
