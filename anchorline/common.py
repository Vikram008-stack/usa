"""Shared helpers: credentials (env only), paths, retrying HTTP, provenance log."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "master"
for d in (RAW, OUT):
    d.mkdir(parents=True, exist_ok=True)

load_dotenv(ROOT / ".env")


def alpaca_headers() -> dict:
    k, s = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not k or not s:
        raise SystemExit("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY in .env")
    return {"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": s}


def get_json(url: str, params: dict | None = None, headers: dict | None = None, retries: int = 6) -> dict:
    """GET with exponential backoff on 429/5xx. Never logs headers."""
    delay = 1.0
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == retries - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 30)
    raise RuntimeError("unreachable")


def log_provenance(dataset: str, source: str, detail: dict) -> None:
    rec = {"dataset": dataset, "source": source, "retrieved_utc": datetime.now(timezone.utc).isoformat(), **detail}
    with open(OUT / "provenance.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
