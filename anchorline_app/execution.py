"""Operating modes and the execution gate.

A research        no orders, historical only
B shadow          live decisions, simulated positions, NO broker orders (default)
C engineering     broker connectivity test; explicit arming; capped; excluded from strategy metrics
D autonomous      only with an approved, VALIDATED configuration and a QUALIFIED decision
P pilot paper     Mesa pilot week only (14-18 Dec 2026): Alpaca PAPER orders for QUALIFIED decisions that pass every safety rule; needs an explicit
                  user approval record; it does NOT claim the strategy passed historical validation (it did not: that evidence is shown separately)

Real-money execution is permanently prohibited: the broker adapter cannot be constructed for any non-paper host.
"""
import json
from pathlib import Path

from . import store
from .brain import SAFETY_LOCKED

MODES = {"A": "Historical research", "B": "Live shadow", "C": "Engineering paper test", "D": "Qualified autonomous paper trading", "P": "Pilot paper trading (Mesa week)"}
ARM_PHRASE = "ARM ENGINEERING PAPER TEST"
PILOT_PHRASE = "ARM PILOT PAPER TRADING"
ENGINEERING_CAP = 2500.0
RUN_META = Path(__file__).resolve().parent.parent / "data" / "master" / "_run_meta.json"


def get_mode() -> str:
    return store.state_get("mode", "B")


def set_mode(mode: str, actor="user", confirm: str = "") -> dict:
    if mode not in MODES:
        raise ValueError("unknown mode")
    if mode == "C" and confirm != ARM_PHRASE:
        raise PermissionError(f"Mode C requires typing the confirmation phrase: {ARM_PHRASE}")
    if mode == "P":
        if confirm != PILOT_PHRASE:
            raise PermissionError(f"Mode P requires typing the confirmation phrase: {PILOT_PHRASE}")
        store.state_set("pilot_approval", {"approved_by": actor, "ts": store.now(), "scope": "Alpaca PAPER only, 2026-12-14..2026-12-18, QUALIFIED decisions, all safety limits"})
    if mode == "D":
        ok, why = validated_strategy_available()
        if not ok:
            raise PermissionError(f"Mode D blocked: {why}")
        if not store.state_get("strategy_approval"):
            raise PermissionError("Mode D blocked: no explicit strategy approval recorded")
    store.state_set("mode", mode)
    store.state_set("engineering_armed", mode == "C")
    store.ex("INSERT INTO change_log(ts,actor,action,version,detail) VALUES(?,?,?,?,?)", (store.now(), actor, "set_mode", None, mode))
    return {"mode": mode, "label": MODES[mode]}


def validated_strategy_available() -> tuple:
    """Mode D requires out-of-sample evidence: a Holm-surviving validation result AND a positive test CI lower bound."""
    try:
        meta = json.loads(RUN_META.read_text(encoding="utf-8"))
    except Exception:
        return False, "no validation record found"
    for src, sel in meta.get("selection", {}).items():
        s = sel.get("selected_on_train_confirmed_on_validation")
        if s and s != "None" and sel.get("val_survives_holm") == "True":
            try:
                if float(sel.get("test_ci_low", "nan")) > 0:
                    return True, f"{src}: {s}"
            except ValueError:
                pass
    return False, "no tested strategy passed validation (selection empty or test CI not above zero)"


def approve_strategy(config_version: int, evidence: str, actor="user") -> dict:
    ok, why = validated_strategy_available()
    if not ok:
        raise PermissionError(f"cannot approve: {why}")
    rec = {"config_version": config_version, "evidence": evidence, "approved_by": actor, "ts": store.now()}
    store.state_set("strategy_approval", rec)
    return rec


def kill_switch_on() -> bool:
    return bool(store.state_get("kill_switch", False))


def set_kill_switch(on: bool, reason: str, actor="system"):
    store.state_set("kill_switch", on)
    store.ex("INSERT INTO change_log(ts,actor,action,version,detail) VALUES(?,?,?,?,?)", (store.now(), actor, "kill_switch_on" if on else "kill_switch_off", None, reason))


def may_submit(decision: dict, violations: list, config_version: int, notional: float) -> tuple:
    """Single choke point for broker orders. Returns (allowed, kind, reasons)."""
    mode = get_mode()
    reasons = []
    if SAFETY_LOCKED["real_money_execution"]:
        return False, None, ["real-money execution is prohibited"]
    if kill_switch_on():
        reasons.append("kill switch active")
    if violations:
        reasons += [f"safety: {v}" for v in violations]
    if mode in ("A", "B"):
        return False, None, reasons + [f"mode {mode} never submits broker orders"]
    if mode == "C":
        if not store.state_get("engineering_armed", False):
            reasons.append("engineering test not armed")
        if notional > ENGINEERING_CAP:
            reasons.append("engineering cap exceeded")
        return (not reasons), "engineering_test", reasons
    if mode == "P":
        from . import mktcal
        if not store.state_get("pilot_approval"):
            reasons.append("pilot paper trading has no recorded approval")
        okw, whyw = mktcal.entry_allowed()
        if not okw:
            reasons.append(whyw)
        if decision.get("status") != "QUALIFIED":
            reasons.append(f"decision status is {decision.get('status')}, not QUALIFIED")
        return (not reasons), "strategy_paper", reasons
    # mode D
    ok, why = validated_strategy_available()
    if not ok:
        reasons.append(f"no validated strategy: {why}")
    appr = store.state_get("strategy_approval")
    if not appr or appr.get("config_version") != config_version:
        reasons.append("active configuration is not the approved one")
    if decision.get("status") != "QUALIFIED":
        reasons.append(f"decision status is {decision.get('status')}, not QUALIFIED")
    return (not reasons), "strategy_paper", reasons
