import copy

import pytest

from anchorline_app import brain, execution, store


def test_default_config_valid_and_active():
    cfg = brain.active()
    assert cfg["_version"] == 1
    assert brain.validate({k: v for k, v in cfg.items() if not k.startswith("_")}) == []
    assert abs(sum(cfg["stage2"]["company_rubric"].values()) - 1) < 1e-9


def test_invalid_weightage_total_rejected():
    cfg = brain.default_config()
    first = next(iter(cfg["stage1"]["news_rubric"]))
    cfg["stage1"]["news_rubric"][first] += 0.1
    assert any("must equal 1.0" in e for e in brain.validate(cfg))
    v = brain.save_draft(cfg)
    with pytest.raises(ValueError):
        brain.activate(v)
    assert brain.active()["_version"] == 1                 # unchanged


def test_version_activation_and_rollback():
    brain.ensure_initialised()
    cfg = brain.default_config()
    cfg["stage4"]["buy_cuts"] = {"full": 90, "standard": 80, "wait": 70}
    v2 = brain.save_draft(cfg, note="stricter buy cuts")
    brain.activate(v2)
    assert brain.active()["stage4"]["buy_cuts"]["full"] == 90
    d = brain.diff(1, v2)
    assert any(x["path"].startswith("stage4.buy_cuts") for x in d)
    nv = brain.rollback(1)
    assert brain.active()["stage4"]["buy_cuts"]["full"] == 85 and nv > v2
    actions = [c["action"] for c in brain.change_log()]
    assert "rollback" in actions and "activate" in actions


def test_safety_rules_cannot_be_edited():
    brain.ensure_initialised()
    cfg = brain.default_config()
    cfg["safety"]["max_single_stock_pct"] = 0.20
    errs = brain.validate(cfg)
    assert any("locked" in e for e in errs)
    with pytest.raises(ValueError):
        brain.activate(brain.save_draft(cfg))
    cfg2 = brain.default_config(); cfg2["stage4"]["tiers"]["Full"] = 0.15
    assert any("single-stock" in e for e in brain.validate(cfg2))


def test_mode_b_default_never_submits():
    assert execution.get_mode() == "B"
    ok, kind, why = execution.may_submit({"status": "QUALIFIED"}, [], 1, 1000)
    assert not ok and any("never submits" in w for w in why)


def test_mode_c_needs_arming_phrase_and_cap():
    with pytest.raises(PermissionError):
        execution.set_mode("C")
    execution.set_mode("C", confirm=execution.ARM_PHRASE)
    ok, kind, _ = execution.may_submit({}, [], 1, 2000)
    assert ok and kind == "engineering_test"
    ok, _, why = execution.may_submit({}, [], 1, 3000)
    assert not ok and "engineering cap exceeded" in why
    ok, _, why = execution.may_submit({}, ["price below $5"], 1, 1000)
    assert not ok


def test_mode_d_blocked_without_validated_strategy():
    with pytest.raises(PermissionError) as e:
        execution.set_mode("D")
    assert "blocked" in str(e.value)       # existing zero-trade / no-validation result must not be bypassed


def test_kill_switch_blocks_everything():
    execution.set_mode("C", confirm=execution.ARM_PHRASE)
    execution.set_kill_switch(True, "test")
    ok, _, why = execution.may_submit({}, [], 1, 1000)
    assert not ok and "kill switch active" in why
