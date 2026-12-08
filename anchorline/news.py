"""Stage 1: historical news from Alpaca News API (paginated, cached per symbol, resumable).

Usage: python -m anchorline.news [--start 2026-04-01] [--end 2026-12-07]
The account's news history was observed to begin 2026-04-29; earlier windows return empty.
"""
import argparse
import json

import pandas as pd

from .common import OUT, RAW, alpaca_headers, get_json, log_provenance

URL = "https://data.alpaca.markets/v1beta1/news"


def fetch_symbol(sym: str, start: str, end: str, headers: dict) -> list[dict]:
    items, token = [], None
    while True:
        p = {"symbols": sym, "start": f"{start}T00:00:00Z", "end": f"{end}T23:59:59Z",
             "limit": 50, "sort": "asc", "include_content": "true"}
        if token:
            p["page_token"] = token
        j = get_json(URL, p, headers)
        items += j.get("news", [])
        token = j.get("next_page_token")
        if not token:
            return items


def main(start: str, end: str) -> None:
    syms = pd.read_csv(OUT / "01_stock_universe.csv").query("type == 'stock'")["symbol"].tolist()
    h = alpaca_headers()
    cache = RAW / "news"
    cache.mkdir(parents=True, exist_ok=True)
    for i, s in enumerate(syms, 1):
        f = cache / f"{s}.jsonl"
        if f.exists():
            continue
        try:
            items = fetch_symbol(s, start, end, h)
        except Exception as e:
            print(f"[{i}/{len(syms)}] {s}: FAILED {type(e).__name__}"); continue
        with open(f, "w", encoding="utf-8") as fh:
            for it in items:
                fh.write(json.dumps(it) + "\n")
        print(f"[{i}/{len(syms)}] {s}: {len(items)} articles")

    rows = {}
    for f in cache.glob("*.jsonl"):
        for line in open(f, encoding="utf-8"):
            a = json.loads(line)
            rows[a["id"]] = a  # dedupe by article id
    df = pd.DataFrame(rows.values())
    df = df.rename(columns={"id": "news_article_id", "source": "publisher", "created_at": "published_at_utc",
                            "updated_at": "updated_at_utc", "url": "source_url", "content": "article_content"})
    df["symbols"] = df["symbols"].apply(lambda x: "|".join(x))
    df["images"] = df["images"].apply(lambda x: json.dumps(x))
    df = df.sort_values("published_at_utc")
    df.to_parquet(OUT / "04_historical_news.parquet", index=False)
    df.drop(columns=["article_content", "images"]).to_csv(OUT / "04_historical_news.csv", index=False)
    log_provenance("04_historical_news", "Alpaca News API v1beta1",
                   {"articles": len(df), "first": df.published_at_utc.min(), "last": df.published_at_utc.max()})
    print(f"04_historical_news: {len(df)} unique articles, {df.published_at_utc.min()} .. {df.published_at_utc.max()}")
    print(df.publisher.value_counts().head(10).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-04-01")
    ap.add_argument("--end", default="2026-12-07")
    a = ap.parse_args()
    main(a.start, a.end)
