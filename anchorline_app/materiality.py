"""News Rubric V2 support: corrected sub-case matching and a category-specific financial-significance assessment.

Research / shadow only: nothing here changes the active (V1) decision path. The five categories (A-E) and all existing sub-cases are preserved.

1. refine_subcase(): the V1 regexes matched substrings, e.g. r"\\bban" matched "Bank/Banner/Banking" (consumer banking apps became "Unfavorable
   regulations"), r"subsid" matched "subsidiary" (marketing copy became "Subsidies"), r"fine" matched "define/refined", r"order" matched "border/recorder".
   V2 uses whole-word patterns. If nothing matches it returns the unspecified label instead of guessing.
2. assess(): deterministic financial significance 0-100 with the evidence that produced it. Marketing campaigns, awards, routine partnerships with no
   disclosed value, minor launches and scheduled events cannot score as material; quantified, disclosed financial impact can.
3. news_score_v2(): credibility 15 / financial significance 40 / company relevance 20 / confirmation 10 / freshness 15, with a hard rule that high
   credibility cannot compensate for missing financial relevance (cap below the 50 cut when significance < 30).
"""
import re

W_NEWS_V2 = {"credibility": .15, "significance": .40, "relevance": .20, "confirmation": .10, "freshness": .15}
SIG_FLOOR_CAP = 30      # below this financial significance the news score is capped under the entry cut
NEWS_CUT = 50

SUBCASE_V2 = {
    "A": [("Future guidance", r"\b(guidance|outlook|forecasts?)\b"), ("Earnings surprise", r"\b(eps|beats?|misses?|earnings)\b"),
          ("Revenue surprise", r"\b(revenues?|sales)\b"), ("Operating margin", r"\bmargins?\b")],
    "B": [("Mergers and acquisitions", r"\b(acquir\w+|acquisitions?|mergers?|merges?|merged|takeover|buyout)\b"), ("Joint ventures", r"\bjoint ventures?\b"),
          ("Strategic partnerships", r"\b(partners?|partnerships?|partnered|collaborat\w+|teams? up)\b"),
          ("Contract cancellations", r"\b(terminat\w+|cancel\w*)\b"),
          ("Large contract wins", r"\b(contracts?|awarded|wins?|won|selected|orders?|supply (agreement|deal))\b"),
          ("Business expansion", r"\bexpan(d|ds|ded|ding|sion)\b"), ("New customer acquisition", r"\bcustomers?\b")],
    "C": [("Product recalls", r"\brecalls?\b"), ("Cybersecurity incidents", r"\b(cyber\w*|ransomware|data breach|hack\w*)\b"),
          ("Product delays", r"\bdelays?\b"), ("Product failures", r"\b(defects?|crash\w*|outages?)\b"),
          ("Patent approvals", r"\bpatents?\b"), ("Product launches", r"\b(launch\w*|unveil\w*|introduc\w+|debut\w*|rolls? out|rollout)\b"),
          ("Technology breakthroughs", r"\bbreakthroughs?\b"), ("Product upgrades", r"\bupgrad\w+\b")],
    "D": [("FDA approvals", r"\bfda\b"), ("Lawsuits", r"\b(lawsuits?|sues?|sued|court|judge|ruling|settle\w*|injunction)\b"),
          ("Investigations", r"\b(investigat\w+|probe|subpoena|antitrust)\b"), ("Fines", r"\b(fines?|fined|penalt(y|ies))\b"),
          ("Regulatory approvals", r"\b(approv\w+|clearance|licen[sc]\w+)\b"), ("Subsidies", r"\b(subsidy|subsidies|subsidi[sz]ed)\b|\bgovernment (grant|funding|incentive)s?\b"),
          ("Unfavorable regulations", r"\b(bans?|banned|sanctions?|regulators?|new regulations?|regulatory (crackdown|action|scrutiny)|restrictions?)\b")],
}
UNSPECIFIED = "Unspecified"

ROUTINE = [  # (pattern, label, penalty). Marketing / routine items: scored low unless a disclosed financial figure rescues them
    (r"\b(campaign|sponsor\w*|celebrat\w+|anniversary|season of|ambassador|brand(ing)? (refresh|launch)|giveaway|contest)\b", "marketing", 45),
    (r"\b(named|recogni[sz]ed|ranked|honou?red|wins? .*award|award[- ]winning|tops? .*list|certified|accolade)\b", "award_or_recognition", 40),
    (r"\b(webinar|conference|summit|keynote|investor day|to present|to attend|to host|fireside|roundtable)\b", "scheduled_event", 50),
    (r"\b(appoints?|names?|promotes?|hires?|joins)\b.*\b(ceo|cfo|chief|president|director|officer|vp|head)\b", "personnel", 30),
    (r"\b(ai (tools?|assistant|features?)|new (app|feature|tool|website)|mobile app|loyalty|rewards?)\b", "consumer_feature", 35),
    (r"\b(partners?|partnered|collaborat\w+|teams? up|integrat\w+|alliance)\b", "routine_partnership", 25),
]
MATERIAL = [  # (pattern, label, bonus)
    (r"\b(raises?|raised|lifts?|boosts?)\b.*\b(guidance|outlook|forecast)\b", "guidance_raise", 20),
    (r"\b(beats?|tops?|exceeds?)\b.*\b(estimates?|expectations|consensus)\b", "beat_expectations", 20),
    (r"\bfda\b.*\b(approv\w+|clear\w+)\b", "fda_approval", 15),
    (r"\b(acquir\w+|acquisition|merger|buyout)\b.*\$\s?[\d.,]+\s?(billion|bn|b\b|million|mm|m\b)", "quantified_deal", 15),
    (r"\b(share )?(buyback|repurchase)\b.*\$\s?[\d.,]+", "quantified_buyback", 10),
]
MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)\s?(billion|million|bn|mm|m\b|b\b)", re.I)


def refine_subcase(category: str, headline: str, summary: str = "") -> str:
    text = f"{headline or ''}. {summary or ''}"
    for name, rx in SUBCASE_V2.get(category, []):
        if re.search(rx, text, re.I):
            return name
    return UNSPECIFIED


def _money(text):
    m = MONEY.search(text or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v * (1e9 if m.group(2).lower() in ("billion", "bn", "b") else 1e6)


def assess(category, subcase, headline, deal_to_revenue_ratio=None, base_table=None) -> dict:
    """Financial significance 0-100 plus evidence. base_table: {(cat, subcase): base} (defaults supplied by the caller from the active rubric)."""
    from anchorline.classify import CAT_BASE, SIG_BASE
    base = (base_table or SIG_BASE).get((category, subcase), CAT_BASE.get(category, 15))
    ev, score = [f"base {base} for {category}/{subcase}"], float(base)
    h = headline or ""
    amt = _money(h)
    labels = []
    for rx, lab, pen in ROUTINE:
        if re.search(rx, h, re.I):
            labels.append(lab)
            if lab == "routine_partnership" and amt:
                continue   # a partnership with a disclosed value is not routine
            score -= pen
            ev.append(f"-{pen} {lab}")
    for rx, lab, bon in MATERIAL:
        if re.search(rx, h, re.I):
            labels.append(lab)
            score += bon
            ev.append(f"+{bon} {lab}")
    if category == "B":
        if deal_to_revenue_ratio is None:
            score = min(score, 40)
            ev.append("cap 40: no disclosed value relative to revenue")
        else:
            bonus = 40 if deal_to_revenue_ratio >= .10 else 30 if deal_to_revenue_ratio >= .05 else 20 if deal_to_revenue_ratio >= .03 else 10 if deal_to_revenue_ratio >= .01 else 0
            score += bonus
            ev.append(f"+{bonus} deal is {deal_to_revenue_ratio * 100:.1f}% of revenue")
    score = max(5.0, min(100.0, score))
    tier = "material" if score >= 70 else "moderate" if score >= 45 else "routine" if "routine_partnership" in labels or "scheduled_event" in labels or "personnel" in labels else "marketing_or_minor"
    return {"financial_significance": round(score, 1), "tier": tier, "labels": labels, "evidence": ev}


def news_score_v2(credibility, significance, relevance, confirmation, freshness=100.0):
    W = W_NEWS_V2
    s = W["credibility"] * credibility + W["significance"] * significance + W["relevance"] * relevance + W["confirmation"] * confirmation + W["freshness"] * freshness
    if significance < SIG_FLOOR_CAP:
        s = min(s, NEWS_CUT - 0.1)   # credibility cannot compensate for missing financial relevance
    return round(s, 1)
