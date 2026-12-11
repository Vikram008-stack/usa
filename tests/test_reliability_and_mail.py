from anchorline_app import mailops, reliability as R


def test_reliability_rule_on_labelled_fixture():
    # labelled historical fixture: (pnl after costs) sequence for one source
    w, seq = 1.0, []
    for pnl in (12.5, -3.0, 0.0, -8.0, 40.0):
        n = R.next_weight(w, pnl)
        seq.append((w, n))
        w = n
    assert seq == [(1.0, 1.05), (1.05, 1.0), (1.0, 1.0), (1.0, 0.95), (0.95, 1.0)]
    assert R.next_weight(1.5, 10) == 1.5 and R.next_weight(0.5, -10) == 0.5          # clamped


def test_instruction_parsing_and_limits():
    assert mailops.parse_instruction("Update position cap to 10%")["param"] == "max_position_pct"
    out = mailops.apply_instruction(mailops.parse_instruction("set max position pct 15"), {})
    assert out[0] == "needs review" or out[0].startswith("refused")                    # looser than the assignment limit: never applied
    o = mailops.apply_instruction(mailops.parse_instruction("Update position cap to 8%"), {})
    assert o[0] == "applied" and o[1] == "max_position_pct" and o[2] == "10" and o[3] == "8.0" and o[4]["max_position_pct"] == 8.0
    assert mailops.apply_instruction(mailops.parse_instruction("buy TSLA now"), {})[0] == "needs review"
    assert mailops.apply_instruction(mailops.parse_instruction("Update position cap to 12%"), {})[0].startswith("refused")


def test_sender_verification():
    import email
    raw = "From: Boss <boss@example.com>\nAuthentication-Results: mx.google.com; dkim=pass header.i=@example.com\nSubject: x\n\nPAUSE TRADING"
    m = email.message_from_string(raw)
    assert mailops.verified_sender(m, ["boss@example.com"])[0] is True
    assert mailops.verified_sender(m, ["other@example.com"])[0] is False               # not on the designated list
    spoof = email.message_from_string("From: boss@example.com\nSubject: x\n\nPAUSE TRADING")
    assert mailops.verified_sender(spoof, ["boss@example.com"])[0] is False            # no authentication evidence
