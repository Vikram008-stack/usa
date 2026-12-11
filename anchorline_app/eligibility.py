"""News eligibility: four plain questions per event, answered only from what was available at decision time.

  1. What specifically happened, when, according to which source?
  2. Which US stock is affected, and what evidence connects the event to it?
  3. What changed that could matter to that company over the next three trading days?
  4. Is there enough credible evidence to send it to investment analysis?

The five categories (A results, B deals, C product/technology, D regulatory/legal, E macro) still organise the news. A genuine event outside them is labelled
"Other event" and assessed on its own evidence. "Unclassified" means the engine could not determine what happened. Neither label decides buy or skip:
the answer to question 4 does, with the decisive evidence or the specific missing fact recorded. Duplicates, wrong-company matches and unsupported rumours
are still rejected elsewhere (classify_one). Investment, risk, cash, sizing and exit checks are untouched.
"""
import re

MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
ANALYST = re.compile(r"price target|target price|\bpt\b|upgrades?|downgrades?|initiates? coverage|reiterates?|maintains .*(rating|buy|sell|hold|outperform|overweight|neutral)|"
                     r"adjusts price|raises? (its )?(rating|target)|lowers? (its )?(rating|target)|ratings? affirm|\banalyst", re.I)
# a separate, verifiable company development cited INSIDE the article text (never inferred from the analyst action)
DEVELOPMENT = [
    ("A", "Future guidance", re.compile(r"\b(company|management|it)\b[^.]{0,60}\b(cut|lowered|raised|reduced|increased|reaffirmed|withdrew|issued)\b[^.]{0,40}\b(guidance|outlook|forecast)\b|"
                                         r"\b(cuts?|lowers?|raises?|reduces?|withdraws?)\b[^.]{0,25}\b(its |full-year |fiscal )?(guidance|outlook|forecast)\b", re.I)),
    ("A", "Earnings surprise", re.compile(r"\b(reported|reports|posted)\b[^.]{0,60}\b(earnings|eps|revenue|quarter)\b[^.]{0,60}\b(beat|missed|above|below|exceed|fell short)", re.I)),
    ("D", "Investigations", re.compile(r"\b(sec|doj|ftc|regulator|prosecutors?)\b[^.]{0,60}\b(investigat|probe|subpoena|charges?|sues|sued)", re.I)),
    ("B", "Mergers and acquisitions", re.compile(r"\b(agreed to|announced|completes?|completed|to) (acquire|buy|merge|be acquired)\b", re.I)),
    ("C", "Product recalls", re.compile(r"\brecall(s|ed)?\b", re.I)),
]
OTHER_KINDS = [  # (key, label, regex, base significance, sentiment or None, plain description)
    ("capital_return", "Capital return", re.compile(r"\b(share |stock )?(buy-?back|repurchase)\b|\b(raises?|increases?|hikes?|boosts?) (its |quarterly |annual )?dividend\b|\bspecial dividend\b|\binitiates? (a )?dividend\b", re.I), 45, "positive", "returns cash to shareholders"),
    ("management", "Management change", re.compile(r"\b(appoints?|names?|elects?|hires?|promotes?|resigns?|steps? down|retire[sd]?|departure|succession)\b.*\b(ceo|cfo|coo|chief|president|chair(man|woman)?|director)\b|\b(ceo|cfo|chief [a-z ]+ officer)\b.*\b(resigns?|steps? down|retire[sd]?|appointed|named|departure)\b", re.I), 40, None, "changes who runs the company"),
    ("capital_markets", "Capital raising", re.compile(r"\b(public offering|secondary offering|prices? .*(notes|offering)|convertible|senior notes|debt offering|share issuance|at-the-market)\b", re.I), 25, None, "changes the company's funding or share count"),
    ("index", "Index change", re.compile(r"\b(added to|joins?|to join|removed from|dropped from)\b.*\b(s&p|nasdaq-100|dow|russell|index)\b", re.I), 35, None, "forces index-fund buying or selling"),
    ("ownership", "Ownership disclosure", re.compile(r"\b13f\b|\bstake in\b|\bvoting interest\b|\btransparency declarations?\b|\bholdings? (in|of)\b", re.I), 10, None, "reports who holds the shares"),
    ("credit", "Credit rating", re.compile(r"\bcredit rating\b|\bratings? (affirm|upgrad|downgrad|outlook)\b|\bmoody'?s\b|\bfitch\b|\bs&p global ratings\b", re.I), 30, None, "changes how lenders rate the company"),
    ("restructuring", "Restructuring", re.compile(r"\bworkforce reductions?\b|\blay-?offs?\b|\bjob cuts?\b|\brestructuring\b|\bplant clos\w+\b", re.I), 35, "negative", "changes the company's cost base and headcount"),
    ("expansion", "Expansion or capital spending", re.compile(r"\b(opens?|opening|intends to open|builds?|break ground)\b.*\b(warehouses?|stores?|plants?|factor(y|ies)|facilit\w+|data cent\w+)\b|\btakes? delivery of\b", re.I), 30, None, "adds capacity or capital spending"),
    ("milestone", "Technical milestone", re.compile(r"\b(flight|field|pilot|clinical) test\b|\bdemonstrates?\b|\bcompletes? .* test\b", re.I), 25, None, "shows a technical capability"),
    ("recognition", "Recognition", re.compile(r"\brecognition\b|\bnamed (to|among)\b|\bawarded .* (best|top)\b|\branks?\b .*\b(best|top)\b", re.I), 5, None, "an award or ranking with no financial effect"),
    ("schedule", "Scheduled notice", re.compile(r"\b(scheduled to (release|report|announce|host|present)|to present|to participate|participat\w+ in|to host|webcast|conference|investor day|schedules?|to report .*(results|earnings)|to announce .*(results|earnings)|earnings call)\b|\bdeclares? .*dividend\b", re.I), 0, None, "announces a date or an appearance"),
]


def _money(t):
    out = []
    for m in MONEY.finditer(t or ""):
        try:
            out.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return out


def analyst_action(headline: str, sym: str) -> dict:
    """Who did what to which target, from the headline text only."""
    h = headline or ""
    firm = re.split(r"\s+(?:adjusts|lowers?|cuts?|raises?|upgrades?|downgrades?|initiates?|reiterates?|maintains|sets|boosts?|trims?|keeps?|reduces?|increases?|price target|ups)\b", re.sub(r"^[A-Z.]+:\s*", "", h), maxsplit=1, flags=re.I)[0].strip()
    nums = _money(h)
    low = h.lower()
    mf, mt = re.search(r"from \$\s?([\d,]+(?:\.\d+)?)", h, re.I), re.search(r"\bto \$\s?([\d,]+(?:\.\d+)?)", h, re.I)
    old_v = float(mf.group(1).replace(",", "")) if mf else (nums[0] if len(nums) >= 2 and not mt else None)
    new_v = float(mt.group(1).replace(",", "")) if mt else (nums[1] if len(nums) >= 2 and not mf else None)
    if old_v is not None and new_v is not None and old_v != new_v:
        direction = "lowered" if new_v < old_v else "raised"       # the numbers decide; the verb "adjusts" says nothing
    elif re.search(r"\b(lowers?|cuts?|trims?|reduces?|downgrades?)\b", low):
        direction = "lowered"
    elif re.search(r"\b(raises?|boosts?|increases?|upgrades?|ups)\b", low):
        direction = "raised"
    else:
        direction = "adjusted"
    kind = "rating" if re.search(r"upgrade|downgrade|initiates|rating|reiterat|maintain", low) and not re.search(r"price target|target price", low) else "target"
    return {"firm": firm[:60] or "An analyst", "direction": direction, "item": kind, "from": old_v, "to": new_v if new_v is not None else (nums[0] if nums else None)}


def separate_development(text: str):
    """Looks for a verifiable company development stated in the article text itself. Returns (category, subcategory, snippet) or None. Never inferred."""
    for cat, sub, rx in DEVELOPMENT:
        m = rx.search(text or "")
        if m:
            s = max(0, m.start() - 60)
            return cat, sub, (text[s:m.end() + 80]).strip()
    return None


def _subject(head: str):
    m = re.search(r"(?:price targets? (?:on|for)|target (?:on|for)|(?:upgrades?|downgrades?|reiterates?|maintains|initiates coverage (?:of|on))\s+)(.+?)(?:\s+(?:to|from|rating|with|price target)\b|$)", head, re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"\b(?:adjusts?|raises?|lowers?|cuts?)\s+(.+?)\s+price target", head, re.I)
    return m.group(1).strip() if m else None


def assess(a: dict, cat: str, sub: str, matched: bool, sent: str, identity_ok: bool, in_head: bool, rumor: bool, official: bool, tag_names=None) -> dict:
    """a: article dict (headline, summary, content, source, url, created_at, symbol). cat/sub/matched: result of the five-category keyword rules."""
    head, summ, cont = a.get("headline") or "", a.get("summary") or "", a.get("content") or ""
    sym, src, when = a.get("symbol"), a.get("source"), a.get("created_at")
    out = {"label": None, "kind": None, "sentiment_override": None, "significance": None, "analyst": None, "separate_development": None, "skip_reason": None}
    body = f"{summ} {cont}"
    is_analyst = bool(ANALYST.search(head))
    if is_analyst:
        act = analyst_action(head, sym)
        if re.match(r"^analysts?\b", act["firm"], re.I):
            act["firm"] = "Analysts"
        if re.search(r"\b(maintains|reiterates)\b", head, re.I) and act["direction"] == "adjusted":
            act["direction"] = "maintained"
        out["analyst"] = act
        names = [n for n in (tag_names or []) if n]
        subj = _subject(head)
        tagged_is_analyst = any(n in act["firm"].lower() for n in names) and not (subj and any(n in subj.lower() for n in names))
        dev = separate_development(body)
        if dev:
            c2, s2, snip = dev
            out.update(label="Other event" if c2 not in "ABCD" else c2, kind="Analyst action citing a separate development", separate_development={"category": c2, "subcategory": s2, "evidence": snip},
                       significance=None)
            out["category_override"], out["subcategory_override"] = c2, s2
            what = f"{act['firm']} {act['direction']} its {sym} {act['item']}; the article also cites a separate development ({s2}): \"{snip[:140]}\""
        elif tagged_is_analyst:
            out.update(label="Other event", kind="Analyst action", significance=5, sentiment_override="neutral")
            out["skip_reason"] = f"Skipped. This is {act['firm']}'s note about {subj or 'another company'}; the {sym} tag points to the analyst, not to the stock the note is about."
            what = f"{act['firm']} {act['direction']} its {act['item']} on {subj or 'another company'}"
        else:
            what = f"{act['firm']} {act['direction']} its {sym} {act['item']}" + (f" from ${act['from']:,.0f} to ${act['to']:,.0f}" if act["from"] and act["to"] else "")
            out.update(label="Other event", kind="Analyst action", significance=15)
            out["skip_reason"] = f"Skipped. {act['firm']} {act['direction']} its {sym} {'target' if act['item'] == 'target' else 'rating'}. We found insufficient evidence to trade on the {'target' if act['item'] == 'target' else 'rating'} change alone."
            out["sentiment_override"] = "neutral"
        out["q1"] = what
    else:
        kind = next((k for k in OTHER_KINDS if k[2].search(head)), None) if not matched else next((k for k in OTHER_KINDS if k[0] == "schedule" and k[2].search(head)), None)
        if matched and not kind:
            out["label"] = cat
            out["q1"] = f"{sub}: {head}"
        elif kind:
            key, label, rx, sig, sentiment, desc = kind
            out.update(label="Other event", kind=label, significance=sig, sentiment_override=sentiment)
            out["q1"] = f"{label}: {head}"
            if key == "schedule":
                out["skip_reason"] = "Skipped. This is a scheduled notice (a date or an appearance); nothing about the company's circumstances changed."
            elif key == "ownership":
                out["skip_reason"] = "Skipped. This reports who holds the shares; it does not change the company's business."
        else:
            out.update(label="Unclassified", kind="Unclassified", significance=10)
            out["q1"] = head
            out["skip_reason"] = "Skipped. We could not determine what happened from the headline and summary."
    # Q2 stock evidence
    out["q2"] = ({"status": "confirmed" if identity_ok else "uncertain", "evidence": ("company named in the headline" if in_head else "company named in the summary") if identity_ok else "identity not confirmed"})
    # Q3 what changed
    if out.get("separate_development"):
        out["q3"] = f"{out['separate_development']['subcategory']} stated in the article text"
    elif out["label"] and out["label"] in "ABCD" and len(out["label"]) == 1:
        out["q3"] = f"{sub}"
    elif out["kind"] in ("Analyst action",):
        out["q3"] = "Only an analyst's opinion changed; no company fact is reported"
    elif kind_desc(out["kind"]):
        out["q3"] = kind_desc(out["kind"])
    else:
        out["q3"] = None
    # Q4
    if out["skip_reason"]:
        out["q4"] = {"enough": False, "missing_fact": out["skip_reason"]}
    elif rumor:
        out["q4"] = {"enough": False, "missing_fact": "unverified rumour"}
    elif not identity_ok:
        out["q4"] = {"enough": False, "missing_fact": "company match not confirmed"}
    else:
        out["q4"] = {"enough": True, "decisive_evidence": f"{'official company statement' if official else 'published report'} from {src or 'unknown source'}" + (f" at {when}" if when else "") + f": {out['q1'][:140]}"}
    out["when"], out["source"] = when, src
    return out


def kind_desc(kind):
    for k in OTHER_KINDS:
        if k[1] == kind:
            return k[5]
    return None


# ---------------------------------------------------------------- source identity (publisher) and freshness: TRIAL inputs, off by default
OFFICIAL_WIRES = ("prnewswire.com", "globenewswire.com", "businesswire.com", "newswire.ca", "accesswire.com", "newswire.com")
AGENCIES = ("reuters.com", "apnews.com", "bloomberg.com", "dowjones.com", "afp.com")
PUBLICATIONS = ("wsj.com", "ft.com", "cnbc.com", "marketwatch.com", "barrons.com", "morningstar.com", "barchart.com", "investors.com", "forbes.com", "fortune.com", "benzinga.com")
TIERS = {"sec": ("SEC filing / official regulatory release", 100), "official": ("Official company release", 95), "agency": ("Established financial news agency", 85),
         "publication": ("Established financial publication", 75), "secondary": ("Unverified secondary source", 40), "rumor": ("Unverified rumor", 0)}


def publisher(url: str, company_tokens=None) -> dict:
    """The actual publisher (from the article URL) and its credibility tier at the configured starting scores. Verified means the domain itself is on a list;
    a company 'newsroom' domain is accepted only when it contains a token of the company's own name. The vendor gives no link to a primary source."""
    import urllib.parse
    host = (urllib.parse.urlparse(url or "").hostname or "").lower().removeprefix("www.")
    tier = "secondary"
    if host.endswith("sec.gov"):
        tier = "sec"
    elif any(host == w or host.endswith("." + w) for w in OFFICIAL_WIRES):
        tier = "official"                        # issuer-distributed press release wire
    elif host.split(".")[0] in ("news", "newsroom", "investor", "investors", "ir", "media") and any(t and t in host for t in (company_tokens or [])):
        tier = "official"
    elif any(host == w or host.endswith("." + w) for w in AGENCIES):
        tier = "agency"
    elif any(host == w or host.endswith("." + w) for w in PUBLICATIONS):
        tier = "publication"
    label, score = TIERS[tier]
    return {"publisher": host or "unknown", "tier": label, "score": score, "verified": tier != "secondary", "primary_source_link": None,
            "note": "primary-source link not supplied by the news vendor"}


FRESHNESS_TRIAL = ((0.5, 100), (2, 80), (6, 60), (24, 40))      # hours -> score; older = 20 (explicit trial schedule, UNVALIDATED)


def freshness_trial(age_hours: float) -> int:
    for h, sc in FRESHNESS_TRIAL:
        if age_hours <= h:
            return sc
    return 20
