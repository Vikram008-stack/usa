"""Regression: keywords must not match inside other words (found in the 11 Dec rubric audit)."""
import re
from anchorline import classify as C


def sub(t):
    for c, nm, rx in C.CAT:
        if rx.search(t):
            for sn, sr in C.SUBCAT.get(c, []):
                if sr.search(t) if hasattr(sr, "search") else re.search(sr, t, re.I):
                    return c, sn
            return c, nm
    return "Other", None


def test_merge_inside_emergent_is_not_an_acquisition():
    assert sub("Emergent Software Achieves Microsoft Frontier Partner Specialization") == ("B", "Strategic partnerships")


def test_fine_inside_refinery_and_settle_inside_stabilisation():
    assert sub("JPMorgan Chase Advising Albemarle on Potential China Refinery Divestment")[1] != "Fines"
    assert sub("Linde plc Issues Post-Offering Stabilisation Notice")[1] != "Lawsuits"


def test_real_events_still_classified():
    assert sub("Acme to acquire Beta in $2 billion deal")[1] == "Mergers and acquisitions"
    assert sub("Acme recalls 10,000 vehicles")[1] == "Product recalls"
    assert sub("FDA approves Acme drug")[1] == "FDA approvals"
    assert C.POS.search("Acme raises guidance") and C.NEG.search("Acme cuts forecast") and not C.NEG.search("Shackleton unveils")
