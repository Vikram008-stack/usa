"""Canonical company identification for news events.

News vendors tag articles with tickers. A tag is evidence, not proof (e.g. "Oracle Commodity Holding Corp." tagged ORCL, "Merck KGaA" tagged MRK).
Each tag is therefore verified against the company's identity record (ticker, SEC CIK, legal name, exchange, aliases, former names) and against
the participant role the tagged company plays in the headline. Anything uncertain is QUARANTINED: it is stored and shown, never scored, and it is
excluded from the comparable-event statistics.

Deterministic rules only (no LLM). Returns {"status": CONFIRMED | QUARANTINED, "rule": ..., "reason": ..., "role": ...}.
"""
import json
import re
from functools import lru_cache

import pandas as pd

from anchorline.common import OUT, RAW

LEGAL = {"inc", "incorporated", "corp", "corporation", "co", "company", "plc", "ltd", "limited", "llc", "lp", "llp", "sa", "nv", "ag", "se", "kgaa",
         "gmbh", "spa", "ab", "asa", "oyj", "bv", "pte", "pty", "trust", "reit", "holding", "holdings", "group", "the", "of", "and", "&"}
FOREIGN_FORMS = {"kgaa", "ag", "se", "gmbh", "nv", "sa", "spa", "ab", "asa", "oyj", "bv", "pte", "pty", "plc", "ltd", "limited"}
DESCRIPTORS_OK = {"inc", "incorporated", "corp", "corporation", "co", "company", "llc", "the", "and", "&"}
# words that end a company-name phrase inside a headline
STOP = set("""announces announced announce reports reported report launches launched launch signs signed sign completes completed complete receives received
receive awards awarded award wins won win secures secured secure acquires acquired acquire acquisition partners partnered partner names named name appoints
appointed appoint releases released release unveils unveiled unveil introduces introduced introduce expands expanded expand selects selected joins joined join
files filed file sets set to for with in on at by from as is are was has have will adds added raises raised prices priced declares declared presents
presented opens opened closes closed extends extended updates updated provides provided delivers delivered achieves achieved posts posted elects elected maintains maintained downgrades downgraded upgrades upgraded adjusts adjusted reduces reduced increases increased boosts boosted cuts cut lowers lowered trims trimmed buys bought sells sold initiates initiated reiterates reiterated remains keeps discusses discussed hires hired says said sees expects expected lifts lifted starts started begins began makes made takes took gets get leads led helps helped plans planned reveals revealed shows showed backs backed sues sued cuts targets targeted rates rated assigns assigned affirms affirmed confirms confirmed warns warned flags flagged tops topped beats beat misses missed hits hit eyes eyed seeks sought weighs weighed unveils holds held lists listed offers offered invests invested commits committed enters entered exits exited cites cited calls called picks picked slashes slashed ups hikes hiked drops dropped trades traded names""".split())
ADVISOR = re.compile(r"\b(acts?|acting|serves?|served|serving)\s+as\s+(the\s+)?((exclusive|sole|lead|financial|joint|placement|capital markets|strategic)\s+)*"
                     r"(advis[eo]r|underwriter|agent|bookrunner|manager|lender|arranger)|\b(joint )?(book-?running|lead) managers?\b|"
                     r"\bunderwriters?\b.*\b(offering|notes)\b|\bpricing of .*offering\b", re.I)
CONTRACT = re.compile(r"^(?P<winner>.+?)\s+(?:is |was |has been |have been )?(?:awarded|wins?|secures?|receives?|selected|lands?|gets?)\b(?P<mid>.*?)\b(?:by|from)\s+(?P<customer>.+)$", re.I)


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9&\s'\-]", " ", (s or "").lower().replace("&", " & "))).strip()


@lru_cache(maxsize=1)
def table():
    """ticker -> identity record built from SEC submissions (CIK, legal name, exchanges, former names) + curated aliases."""
    from anchorline import classify as C
    al = C.aliases()
    out = {}
    for s in pd.read_csv(OUT / "01_stock_universe.csv").query("type == 'stock'")["symbol"]:
        rec = {"ticker": s, "cik": None, "legal_name": None, "exchanges": [], "former_names": [], "aliases": al.get(s, [])}
        f = RAW / "edgar" / f"{s}_subs.json"
        if f.exists():
            j = json.loads(f.read_text(encoding="utf-8"))
            rec.update(cik=j.get("cik"), legal_name=j.get("name"), exchanges=j.get("exchanges") or [],
                       former_names=[x.get("name") for x in (j.get("formerNames") or []) if x.get("name")])
        toks = [t for t in _norm(rec["legal_name"]).split() if t not in LEGAL]
        rec["canonical_tokens"] = set(toks)
        rec["legal_form_tokens"] = {t for t in _norm(rec["legal_name"]).split() if t in LEGAL}
        out[s] = rec
    return out


def _find(alias, text):
    m = re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", text)
    return m


def _phrase_after(headline_norm_tokens, i0):
    """Company-name phrase starting at token index i0: extend until a headline verb / preposition. Returns tokens."""
    out = []
    for t in headline_norm_tokens[i0:i0 + 6]:
        if t in STOP:
            break
        out.append(t)
    return out


def check(symbol: str, headline: str, summary: str = "") -> dict:
    rec = table().get(symbol)
    head = _norm(headline)
    if not rec:
        return {"status": "QUARANTINED", "rule": "unknown_ticker", "reason": f"{symbol} is not in the identity table", "role": None}
    names = [n for n in (rec["aliases"] + [_norm(x) for x in rec["former_names"]]) if n]
    names = sorted(set(names), key=len, reverse=True)
    hit = None
    for a in names:
        m = _find(_norm(a), head)
        if m:
            hit = (a, m)
            break
    if hit is None and len(symbol) > 1 and re.search(rf"\b{re.escape(symbol)}\b", headline or ""):
        hit = (symbol.lower(), None)
    if hit is None:
        in_sum = any(_find(_norm(a), _norm(summary)) for a in names) if summary else False
        if not in_sum:
            return {"status": "QUARANTINED", "rule": "no_alias_in_text", "reason": "no name or alias of the tagged company appears in the headline or summary", "role": None}
        return {"status": "CONFIRMED", "rule": "alias_in_summary_only", "reason": "company named in summary, not headline", "role": "mentioned"}
    alias, m = hit
    toks = head.split()
    # ---- extended-name conflict: "<alias> <extra words> <legal form>" where the extras are not part of the canonical name
    if m is not None:
        i0 = len(head[:m.start()].split())
        phrase = _phrase_after(toks, i0)
        end = next((k for k, t in enumerate(phrase) if t in LEGAL and t not in {"the", "of", "and"}), None)
        if end is not None:
            name_toks = phrase[:end + 1]
            extras = {t for t in name_toks if t not in LEGAL} - rec["canonical_tokens"] - {_norm(alias)} - set(_norm(alias).split())
            foreign = {t for t in name_toks if t in FOREIGN_FORMS} - rec["legal_form_tokens"]
            if extras or foreign:
                return {"status": "QUARANTINED", "rule": "extended_company_name",
                        "reason": f"headline names '{' '.join(name_toks)}', which differs from the canonical '{rec['legal_name']}' (extra: {sorted(extras | foreign)})", "role": "different_entity"}
    # ---- participant role
    cm = CONTRACT.match(headline or "")
    if cm:
        in_win = _find(_norm(alias), _norm(cm.group("winner"))) is not None
        in_cus = _find(_norm(alias), _norm(cm.group("customer"))) is not None
        if in_cus and not in_win:
            return {"status": "QUARANTINED", "rule": "participant_role", "reason": "tagged company is the customer/awarding party, not the contract winner", "role": "customer"}
    if ADVISOR.search(headline or ""):
        return {"status": "QUARANTINED", "rule": "participant_role", "reason": "tagged company acts as advisor/underwriter/agent; the news is about its client", "role": "service_provider"}
    return {"status": "CONFIRMED", "rule": "alias_in_headline", "reason": "name matches canonical identity", "role": "subject"}


AUDIT_FILE = OUT / "B_identity_audit.csv"


def audit_history(force=False) -> pd.DataFrame:
    """Re-checks every historical classified article. Cached to B_identity_audit.csv (rebuilt when missing or forced)."""
    if AUDIT_FILE.exists() and not force:
        return pd.read_csv(AUDIT_FILE, dtype={"news_article_id": str})
    d = pd.read_parquet(OUT / "05_classified_news.parquet", columns=["news_article_id", "symbol", "published_at_utc", "headline", "event_category", "event_subcategory"])
    res = [check(s, h) for s, h in zip(d.symbol, d.headline.fillna(""))]
    d["news_article_id"] = d["news_article_id"].astype(str)
    d["identity_status"] = [r["status"] for r in res]
    d["identity_rule"] = [r["rule"] for r in res]
    d["identity_role"] = [r["role"] for r in res]
    d["identity_reason"] = [r["reason"] for r in res]
    d.to_csv(AUDIT_FILE, index=False)
    return d


@lru_cache(maxsize=1)
def quarantined_events() -> frozenset:
    """{(event_id, symbol)} whose ticker tag is uncertain; their outcomes are excluded from every comparable-event statistic."""
    a = audit_history()
    q = a[a.identity_status == "QUARANTINED"]
    return frozenset((f"NEWS-{i}", s) for i, s in zip(q.news_article_id, q.symbol))
