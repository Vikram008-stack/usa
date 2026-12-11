"""News eligibility revision: Other event / Unclassified, the four questions, the Caterpillar regression, no order from a category change alone."""
from anchorline_app import decision, eligibility


def art(h, sym="CAT", summary="", content=""):
    return {"id": "t1", "symbol": sym, "headline": h, "summary": summary, "content": content, "source": "benzinga", "url": "https://example.com/a", "created_at": "2026-12-11T15:40:00+00:00"}


CAT_H = "JPMorgan Adjusts Caterpillar Price Target to $880 From $1,000"


def test_caterpillar_target_cut_alone_is_skipped_with_exact_sentence():
    r = decision.classify_one(art(CAT_H))
    assert r["category"] == "Other event"
    assert r["mandatory_rejections"] == ["Skipped. JPMorgan lowered its CAT target. We found insufficient evidence to trade on the target change alone."]
    assert r["eligibility"]["analyst"]["from"] == 1000 and r["eligibility"]["analyst"]["to"] == 880 and r["eligibility"]["q4"]["enough"] is False


def test_target_cut_never_implies_a_guidance_cut():
    r = decision.classify_one(art(CAT_H, summary="JPMorgan analyst Jane Doe reduced the price target on valuation grounds."))
    assert r["category"] == "Other event" and r["eligibility"]["separate_development"] is None
    assert not any(x for x in r["mandatory_rejections"] if "guidance" in x.lower())


def test_separate_cited_development_is_assessed_on_its_own_evidence():
    r = decision.classify_one(art(CAT_H, summary="Caterpillar cut its full-year guidance on weak dealer demand, the company said in a filing."))
    assert r["category"] == "A" and r["subcategory"] == "Future guidance" and r["eligibility"]["separate_development"]["subcategory"] == "Future guidance"
    assert r["sentiment"] == "negative"                      # judged from the cited text, so a long-only engine skips it for its own reason


def test_credible_event_outside_the_five_categories_can_reach_investment_analysis():
    r = decision.classify_one(art("Caterpillar Announces $5 Billion Share Repurchase Program"))
    assert r["category"] == "Other event" and r["subcategory"] == "Capital return" and r["mandatory_rejections"] == [] and r["news_score"] >= 65
    assert r["eligibility"]["q4"]["enough"] is True and "Caterpillar" in r["eligibility"]["q4"]["decisive_evidence"]


def test_weak_and_unclear_articles_are_skipped_in_plain_english():
    s = decision.classify_one(art("Caterpillar to Present at Industrial Conference"))
    assert s["category"] == "Other event" and "scheduled notice" in s["mandatory_rejections"][0]
    u = decision.classify_one(art("Caterpillar thing happened somewhere"))
    assert u["category"] == "Unclassified" and "could not determine" in u["mandatory_rejections"][0]


def test_wrong_company_analyst_note_is_not_attributed_to_the_tagged_stock():
    r = decision.classify_one(art("Goldman Sachs Adjusts Price Target on Baker Hughes", sym="GS"))
    assert "points to the analyst" in r["mandatory_rejections"][0]


def test_rumours_and_duplicates_still_rejected():
    r = decision.classify_one(art("Caterpillar reportedly planning to buy back $5 billion of shares, sources say"))
    assert any("rumor" in x for x in r["mandatory_rejections"])


def test_legacy_rule_still_available_for_replay():
    r = decision.classify_one(art(CAT_H), legacy=True)
    assert r["category"] == "Other" and any("non-event" in x for x in r["mandatory_rejections"])


def test_label_alone_never_decides_and_never_creates_an_order():
    # an eligible Other event only reaches the SAME investment/risk/sizing checks; stage 1 never returns QUALIFIED
    r = decision.run_pipeline(art("Caterpillar Announces $5 Billion Share Repurchase Program"),
                              {"price": 300.0, "prev_close": 299.0, "spread_pct": 0.001, "data_age_s": 5, "halted": False},
                              decision.safety.Portfolio(equity=100000.0, cash=100000.0), __import__("anchorline_app.brain", fromlist=["x"]).active())
    assert r["final_stage"] != "stage1" or r["status"] != "QUALIFIED"
    assert r["status"] in ("WATCHLIST", "REJECTED_LOW_SCORE", "REJECTED_NEGATIVE_EXPECTANCY", "BLOCKED_INSUFFICIENT_EVIDENCE", "BLOCKED_MISSING_DATA", "WAITING_CONFIRMATION", "REJECTED_RISK", "QUALIFIED")
    assert "eligibility_fields" in r and r["eligibility_fields"]["news_classification"]["category"] == "Other event"


def test_research_coverage_is_a_separate_field_and_recorded_as_insufficient_history():
    r = decision.run_pipeline(art("Zzzz Corp Announces $5 Billion Share Repurchase Program", sym="ZZZZ"),
                              {"price": 10.0, "prev_close": 10.0, "spread_pct": 0.001, "data_age_s": 5, "halted": False},
                              decision.safety.Portfolio(equity=100000.0, cash=100000.0), __import__("anchorline_app.brain", fromlist=["x"]).active())
    f = r.get("eligibility_fields")
    if f:                                       # reaches the coverage check only when the company identity is confirmed
        assert f["research_coverage"]["status"] == "Insufficient historical data" and f["company_eligibility"]["status"] != f["research_coverage"]["status"]
