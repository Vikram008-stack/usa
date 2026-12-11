"""Stage 1: rule-based news classification and scoring (initial hypotheses; validated in validate.py).

Output: 05_classified_news.csv/.parquet
Every weight / base score below is an INITIAL HYPOTHESIS from the spec, not a fitted value.
"""
import hashlib
import json
import re
from datetime import timedelta

import numpy as np
import pandas as pd

from .common import OUT, RAW, log_provenance

W_NEWS = {"credibility": .25, "significance": .25, "relevance": .20, "confirmation": .15, "freshness": .15}

# ---- company aliases (ticker-mapping check) -------------------------------------------------
GENERIC = {"united", "american", "general", "international", "first", "national", "global", "the", "new", "bank"}
SUFFIX = r"\b(inc|incorporated|corp|corporation|co|company|plc|ltd|limited|holdings|holding|group|the|de|nv|sa|ag|lp|n\.v\.)\b\.?"
EXTRA = {"GOOGL": ["google", "alphabet"], "META": ["facebook", "meta platforms", "instagram", "whatsapp"],
         "AMZN": ["amazon", "aws"], "V": ["visa"], "MA": ["mastercard"], "T": ["at&t"], "C": ["citigroup", "citi"],
         "DIS": ["disney"], "WFC": ["wells fargo"], "GS": ["goldman"], "MS": ["morgan stanley"],
         "JPM": ["jpmorgan", "chase"], "BAC": ["bank of america", "bofa"], "UPS": ["united parcel"],
         "TMUS": ["t-mobile"], "KO": ["coca-cola", "coca cola"], "PEP": ["pepsico", "pepsi"], "PG": ["procter"],
         "LLY": ["eli lilly", "lilly"], "UNH": ["unitedhealth"], "ABBV": ["abbvie"], "CMCSA": ["comcast"],
         "MDLZ": ["mondel"], "PM": ["philip morris"], "MO": ["altria"], "D": ["dominion"], "O": ["realty income"],
         "SPG": ["simon property"], "PSA": ["public storage"], "CCI": ["crown castle"], "AMT": ["american tower"],
         "HD": ["home depot"], "LOW": ["lowe's", "lowes"], "BA": ["boeing"], "GE": ["ge aerospace", "general electric"],
         "DOW": ["dow inc", "dow chemical"], "NEM": ["newmont"], "SLB": ["schlumberger", "slb"], "CL": ["colgate"],
         "NFLX": ["netflix"], "TSLA": ["tesla"], "COST": ["costco"], "WMT": ["walmart"], "NKE": ["nike"]}


def aliases() -> dict:
    out = {}
    for s in pd.read_csv(OUT / "01_stock_universe.csv").query("type == 'stock'")["symbol"]:
        names = set(EXTRA.get(s, []))
        f = RAW / "edgar" / f"{s}_subs.json"
        if f.exists():
            nm = json.loads(f.read_text(encoding="utf-8")).get("name", "").lower()
            nm = re.sub(SUFFIX, "", nm.replace("&", " and ")).replace(",", " ").strip()
            nm = re.sub(r"\s+", " ", nm)
            if nm:
                names.add(nm)
                w = nm.split()[0]
                if len(w) >= 4 and w not in GENERIC:
                    names.add(w)
        out[s] = sorted(n for n in names if n)
    return out


# ---- category rules --------------------------------------------------------------------------
OTHER = re.compile(r"price target|maintains .*rating|reiterates|upgrades|downgrades|initiates coverage|"
                   r"adjusts price|analyst|participat|to present|conference|webcast|to host|schedules|"
                   r"to report .*(results|earnings)|to announce .*(results|earnings)|earnings call|"
                   r"declares .*dividend|voting interest|13f|stake in|ratings? affirm|credit rating", re.I)
CAT = [
    ("A", "Financial results", re.compile(r"(reports?|posts?|delivers?|announces?|releases?)\b.{0,50}(results|earnings|quarter|"
        r"revenue|profit)|financial results|guidance|outlook|forecast|\beps\b|beats? |misses? |tops? estimates|"
        r"\bq[1-4]\b.*(results|earnings)", re.I)),
    ("C", "Product failure/security", re.compile(r"recall|cyber|ransomware|data breach|hack|outage|product delay|delays? (launch|release)|"
        r"defect|crash|emergency", re.I)),
    ("D", "Regulatory and legal", re.compile(r"\bfda\b|approval|approves?|approved|clearance|licen[sc]e|lawsuit|sues?|sued|court|judge|"
        r"ruling|settle|fined?|penalt|investigat|probe|\bsec\b|\bdoj\b|\bftc\b|antitrust|\bban(s|ned)?\b|sanction|"
        r"subsid|regulator|\bferc\b|\bcms\b|injunction|subpoena", re.I)),
    ("E", "Macroeconomic", re.compile(r"\bfed\b|fomc|interest rate|rate cut|rate hike|inflation|\bcpi\b|jobs report|payroll|\bgdp\b|"
        r"tariff|trade war|oil price|opec|treasury yield|geopolit|market sell-?off|recession", re.I)),
    ("B", "Business deals", re.compile(r"acqui(re|res|red|sition)|merger|\bmerge|joint venture|partner|collaborat|contract|awarded|"
        r"\bwins?\b|selected (by|as)|order|agreement|\bdeal\b|customer|expan(d|ds|sion)|divest|spin-?off|"
        r"terminat|cancel|supply|invest(s|ment)? in|financing", re.I)),
    ("C", "Product and technology", re.compile(r"launch|unveil|introduc|new product|upgrade|breakthrough|patent|commerciali|rollout|"
        r"debut|release(s)? .*(model|version|chip|platform)|announces .*(new|next-gen)|ai\b", re.I)),
]
SUBCAT = {
    "A": [("Future guidance", r"guidance|outlook|forecast"), ("Earnings surprise", r"\beps\b|beats?|misses?|earnings"),
          ("Revenue surprise", r"revenue|sales"), ("Operating margin", r"margin")],
    "B": [("Mergers and acquisitions", r"acqui|merger|merge"), ("Joint ventures", r"joint venture"),
          ("Strategic partnerships", r"partner|collaborat"), ("Contract cancellations", r"terminat|cancel"),
          ("Large contract wins", r"contract|awarded|wins?\b|selected|order|supply"), ("Business expansion", r"expan"),
          ("New customer acquisition", r"customer")],
    "C": [("Product recalls", r"recall"), ("Cybersecurity incidents", r"cyber|ransomware|breach|hack"),
          ("Product delays", r"delay"), ("Product failures", r"defect|crash|outage|emergency"),
          ("Patent approvals", r"patent"), ("Product launches", r"launch|unveil|introduc|debut|rollout"),
          ("Technology breakthroughs", r"breakthrough"), ("Product upgrades", r"upgrade")],
    "D": [("FDA approvals", r"\bfda\b"), ("Lawsuits", r"lawsuit|sues?|sued|court|judge|ruling|settle|injunction"),
          ("Investigations", r"investigat|probe|subpoena|antitrust"), ("Fines", r"fine|penalt"),
          ("Regulatory approvals", r"approv|clearance|licen"), ("Subsidies", r"subsid"),
          ("Unfavorable regulations", r"\bban|sanction|regulator")],
    "E": [("Interest-rate changes", r"\bfed\b|fomc|rate"), ("Inflation surprises", r"inflation|cpi"),
          ("Employment data", r"jobs|payroll"), ("GDP growth", r"gdp"), ("Tariff changes", r"tariff|trade war"),
          ("Commodity price changes", r"oil|opec"), ("Geopolitical developments", r"geopolit|sanction")],
}
POS = re.compile(r"\bbeat|raises?|raised|record|approv|wins?\b|awarded|expand|launch|surge|strong|growth|upgrade[sd]?\b|"
                 r"increases? (its )?(dividend|guidance|forecast|outlook)|breakthrough|selected|completes|secures|"
                 r"exceed|accelerat|partner|unveil|boost|tops", re.I)
NEG = re.compile(r"\bmiss|cuts?\b|lowers?|reduces?|declin|falls?\b|recall|lawsuit|sued|sues|probe|investigat|fined?\b|"
                 r"penalt|delay|halt|\bban|cancel|terminat|loses?\b|lay ?offs?|breach|warns?|downgrade|fails?|denied|"
                 r"denies|injunction|bankrupt|resign|sell-?off|plunge|slump|defect|emergency|outage|shortfall", re.I)
RUMOR = re.compile(r"reportedly|rumou?r|sources say|according to sources|speculat|unconfirmed|could be|said to be", re.I)
OFFICIAL = re.compile(r"\b(announces?|reports?|declares?|completes?|signs?|receives?|launches?|unveils?|reaffirms?|"
                      r"updates?|raises?|acquires?|secures?|wins?|enters?|appoints?|introduces?|delivers?)\b", re.I)
HEDGED = re.compile(r"\b(plans?|expects?|in talks|considering|may|could|exploring|intends?|proposed|seeks?|to acquire)\b", re.I)
MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)\s?(billion|million|bn|mm|m\b|b\b)", re.I)
SIG_BASE = {("A", "Future guidance"): 75, ("A", "Earnings surprise"): 80, ("A", "Revenue surprise"): 70,
            ("A", "Operating margin"): 60, ("B", "Mergers and acquisitions"): 60, ("B", "Large contract wins"): 45,
            ("B", "Contract cancellations"): 55, ("D", "FDA approvals"): 75, ("D", "Fines"): 55,
            ("D", "Investigations"): 55, ("D", "Lawsuits"): 45, ("C", "Product recalls"): 60,
            ("C", "Cybersecurity incidents"): 55, ("C", "Product launches"): 40}
def _wb(rx):
    """Every alternative must start at a word boundary, so a keyword cannot match inside another word
    ("merge" inside "Emergent", "order" inside "border", "hack" inside "Shackleton"). Stems still match their own endings ("acqui" -> "acquires")."""
    if isinstance(rx, str):
        return r"\b(?:" + rx + ")"
    return re.compile(r"\b(?:" + rx.pattern + ")", rx.flags)


CAT = [(c, nm, _wb(rx)) for c, nm, rx in CAT]
SUBCAT = {k: [(n_, _wb(r_)) for n_, r_ in v] for k, v in SUBCAT.items()}
POS, NEG, RUMOR = _wb(POS), _wb(NEG), _wb(RUMOR)

CAT_BASE = {"A": 65, "B": 35, "C": 35, "D": 45, "E": 30}
STOP = set("a an the and or of to in on for with by at from as is are its it's inc corp co company announces announce reports "
           "report new says said will after into over under amid than that this their his her".split())


def tokens(text: str) -> frozenset:
    return frozenset(t for t in re.findall(r"[a-z0-9$%.]+", text.lower()) if t not in STOP and len(t) > 2)


def ttm_revenue(f: pd.DataFrame) -> dict:
    """Latest annual revenue per symbol with filing dates -> dict symbol -> sorted [(filed, value)] (point-in-time)."""
    r = f[(f.metric == "Revenue") & (f.form.isin(["10-K", "10-K/A"])) & (f.unit == "USD")].copy()
    r["dur"] = (pd.to_datetime(r.period_end) - pd.to_datetime(r.period_start)).dt.days
    r = r[(r.dur > 330) & (r.dur < 380)].sort_values(["symbol", "filed"])
    return {s: list(zip(g["filed"], g["value"])) for s, g in r.groupby("symbol")}


def revenue_asof(series: list, date: str):
    v = None
    for filed, val in series:
        if filed <= date:
            v = val
        else:
            break
    return v


def parse_money(text: str):
    m = MONEY.search(text)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    u = m.group(2).lower()
    return n * (1e9 if u in ("billion", "bn", "b") else 1e6)


def classify() -> pd.DataFrame:
    news = pd.read_parquet(OUT / "04_historical_news.parquet")
    facts = pd.read_parquet(OUT / "06_company_fundamentals.parquet", columns=["symbol", "metric", "unit", "form", "period_start", "period_end", "filed", "value"])
    rev = ttm_revenue(facts)
    al = aliases()
    rows = []
    for r in news.itertuples(index=False):
        sym = r.symbols.split("|")[0]
        head, summ, cont = (r.headline or ""), (r.summary or ""), (r.article_content or "")
        text = f"{head}. {summ}"
        low = (text + " " + cont).lower()
        reject = []
        if not r.published_at_utc:
            reject.append("missing original publication timestamp")
        # category
        cat, sub = "Other", "Non-event (analyst note, schedule, conference)"
        if not OTHER.search(head):
            for c, nm, rx in CAT:
                if rx.search(head) or rx.search(summ):
                    cat = c; sub = nm
                    for sn, srx in SUBCAT.get(c, []):
                        if re.search(srx, text, re.I):
                            sub = sn; break
                    break
        # sentiment
        p, n = len(POS.findall(head)) * 2 + len(POS.findall(summ)), len(NEG.findall(head)) * 2 + len(NEG.findall(summ))
        sent = "mixed" if p and n and abs(p - n) <= 1 else "positive" if p > n else "negative" if n > p else "neutral"
        # relevance / ticker mapping
        names = al.get(sym, [])
        in_head = any(a in head.lower() for a in names) or bool(re.search(rf"\b{re.escape(sym)}\b", head)) and len(sym) > 1
        in_text = any(a in low for a in names)
        relevance = 100 if in_head else 60 if in_text else 15
        if not in_head and not in_text:
            reject.append("incorrect ticker mapping")
        # confirmation, credibility
        rumor = bool(RUMOR.search(text))
        conf = 15 if rumor else 55 if HEDGED.search(head) else 100 if OFFICIAL.search(head) else 70
        if rumor:
            cred = 0; reject.append("unverified rumor")
        elif in_head and OFFICIAL.search(head) and not re.search(r"analyst|rating|price target", head, re.I):
            cred = 95    # official company announcement redistributed by aggregator (assumption)
        else:
            cred = 60    # aggregator-republished third-party news (single publisher: fiscal.ai)
        # significance
        sig = SIG_BASE.get((cat, sub), CAT_BASE.get(cat, 15))
        amt = parse_money(text + " " + cont[:300])
        rev_pit = revenue_asof(rev.get(sym, []), str(r.published_at_utc)[:10]) if r.published_at_utc else None
        ratio = (amt / rev_pit) if (amt and rev_pit) else None
        if cat == "B" and ratio is not None:
            sig += 40 if ratio >= .10 else 30 if ratio >= .05 else 20 if ratio >= .03 else 10 if ratio >= .01 else 0
        if cat == "Other":
            sig = 10
        sig = min(sig, 100)
        fresh = 100  # freshness is applied at decision time in the simulator (decays with entry delay)
        score = (W_NEWS["credibility"] * cred + W_NEWS["significance"] * sig + W_NEWS["relevance"] * relevance
                 + W_NEWS["confirmation"] * conf + W_NEWS["freshness"] * fresh)
        if cat == "Other":
            reject.append("non-event category (outside five primary categories)")
        rows.append({"news_article_id": r.news_article_id, "symbol": sym, "published_at_utc": r.published_at_utc,
                     "headline": head, "publisher": r.publisher, "event_category": cat, "event_subcategory": sub,
                     "sentiment": sent, "score_credibility": cred, "score_significance": sig,
                     "score_relevance": relevance, "score_confirmation": conf, "score_freshness": fresh,
                     "deal_value_usd": amt, "deal_to_revenue_ratio": ratio, "news_score": round(score, 1),
                     "_reject": reject})
    df = pd.DataFrame(rows).sort_values(["symbol", "published_at_utc"]).reset_index(drop=True)

    # duplicate-event detection: same symbol, within 72h, token Jaccard >= 0.6 -> points to first article
    df["duplicate_event_id"] = df["news_article_id"]
    for sym, g in df.groupby("symbol"):
        seen = []  # (time, tokens, event_id)
        for i, r in g.iterrows():
            t = pd.Timestamp(r.published_at_utc); tk = tokens(r.headline)
            ev = r.news_article_id
            for (t0, tk0, ev0) in seen[::-1]:
                if t - t0 > timedelta(hours=72):
                    break
                if tk and tk0 and len(tk & tk0) / len(tk | tk0) >= .6:
                    ev = ev0; break
            df.at[i, "duplicate_event_id"] = ev
            seen.append((t, tk, ev))
    dup = df.duplicated("duplicate_event_id", keep="first")
    # invalidation: later negation of the same event (terminate/cancel/withdraw/retract) within 3 days
    inval = pd.Series(False, index=df.index)
    neg_rx = re.compile(r"terminat|cancel|withdraw|retract|correction|calls off|scrap", re.I)
    for sym, g in df.groupby("symbol"):
        g = g.sort_values("published_at_utc")
        for i, r in g.iterrows():
            if not neg_rx.search(r.headline):
                continue
            t = pd.Timestamp(r.published_at_utc); tk = tokens(r.headline)
            prev = g[(g.index != i) & (pd.to_datetime(g.published_at_utc) < t)
                     & (pd.to_datetime(g.published_at_utc) >= t - timedelta(days=3))]
            for j, p in prev.iterrows():
                if len(tk & tokens(p.headline)) / max(1, len(tk | tokens(p.headline))) >= .3:
                    inval[j] = True
    df["invalidated_by_followup"] = inval
    out = []
    for i, r in df.iterrows():
        rj = list(r["_reject"])
        if dup[i]:
            rj.append("duplicate event")
        if inval[i]:
            rj.append("invalidated by subsequent announcement")
        if r.event_category in "ABCDE" and r.deal_value_usd is None and r.event_category == "B" and r.sentiment == "neutral":
            pass
        out.append("; ".join(rj))
    df["mandatory_rejection"] = out
    df["news_decision"] = np.select(
        [df.mandatory_rejection != "", df.news_score >= 80, df.news_score >= 65, df.news_score >= 50],
        ["Reject (mandatory)", "Priority investment analysis", "Standard investment analysis",
         "Wait for additional confirmation"], default="Reject (score < 50)")
    df = df.drop(columns="_reject")
    df.to_csv(OUT / "05_classified_news.csv", index=False)
    df.to_parquet(OUT / "05_classified_news.parquet", index=False)
    log_provenance("05_classified_news", "anchorline.classify (rule-based)", {"rows": len(df)})
    return df


if __name__ == "__main__":
    d = classify()
    print(d.event_category.value_counts().to_string())
    print(d.news_decision.value_counts().to_string())
    print(d.sentiment.value_counts().to_string())
    print(d.mandatory_rejection.str.split("; ").explode().value_counts().head(8).to_string())
