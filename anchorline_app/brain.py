"""Master Brain: versioned, editable configuration for all five stages.

Starts from the existing rubric workbook (reports/Anchorline_rubrics_and_matrices.xlsx). Safety rules are LOCKED:
a configuration can only be activated if its safety block equals SAFETY_LOCKED, so no edit (manual or automatic)
can weaken the hard limits through this interface.
"""
import copy
import json
from pathlib import Path

import pandas as pd

from . import store

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = ROOT / "reports" / "Anchorline_rubrics_and_matrices.xlsx"

SAFETY_LOCKED = {
    "max_single_stock_pct": 0.10, "max_sector_pct": 0.25, "risk_per_trade_pct": 0.002, "max_aggregate_open_risk_pct": 0.01,
    "max_daily_loss_pct": 0.02, "max_pilot_drawdown_pct": 0.05, "max_positions": 10, "min_adv_usd": 10_000_000,
    "max_spread_pct": 0.005, "min_price_usd": 5.0, "max_hold_trading_days": 3, "starting_capital": 100_000.0,
    "real_money_execution": False,
}

RUBRIC_KEYS = ["stage1.news_rubric", "stage2.company_rubric", "stage2.event_rubric", "stage3.risk_rubric", "stage4.buy_rubric", "stage5.exit_rubric"]


def _sheet(name):
    try:
        return pd.read_excel(WORKBOOK, sheet_name=name)
    except Exception:
        return None


def _weights(name, label_col="parameter"):
    s = _sheet(name)
    if s is None:
        return None
    return {str(r[label_col]): float(r["weight"]) for _, r in s.iterrows()}


def _records(name):
    s = _sheet(name)
    return None if s is None else json.loads(s.to_json(orient="records"))


def default_config() -> dict:
    """Built from the workbook where possible (source of truth), with the brief's constants as fallback."""
    cfg = {
        "stage1": {
            "news_rubric": _weights("S1_news_rubric") or {"Source credibility": .25, "Financial significance": .25, "Company-specific relevance": .20, "Event confirmation": .15, "News freshness": .15},
            "source_credibility": {r["source"]: r["initial_score"] for r in (_records("S1_source_credibility") or [])},
            "decision_bands": [{"min": 80, "decision": "Priority investment analysis"}, {"min": 65, "decision": "Standard investment analysis"},
                               {"min": 50, "decision": "Wait for additional confirmation"}, {"min": 0, "decision": "Reject"}],
            "mandatory_rejections": [r["rule"] for r in (_records("S1_mandatory_rejections") or [])],
            "financial_results_thresholds": {"eps_surprise": 0.05, "revenue_surprise": 0.02, "operating_margin_pp": 1.0, "guidance_revision": 0.03},
            "subcases": {
                "A": ["Earnings surprise", "Revenue surprise", "Operating margin", "Future guidance"],
                "B": ["New customer acquisition", "Large contract wins", "Strategic partnerships", "Government contracts", "Mergers and acquisitions", "Joint ventures",
                      "Business expansion", "Contract cancellations", "Customer losses", "Failed acquisitions"],
                "C": ["Product launches", "Product upgrades", "Technology breakthroughs", "Commercialization", "Strong customer adoption", "Patent approvals",
                      "Product delays", "Product recalls", "Product failures", "Cybersecurity incidents"],
                "D": ["FDA approvals", "Regulatory approvals", "Government licenses", "Favorable judgments", "Subsidies", "Investigations", "Lawsuits", "Fines",
                      "Product bans", "License revocations", "Unfavorable regulations"],
                "E": ["Interest-rate changes", "Inflation surprises", "Employment data", "GDP growth", "Tariff changes", "Trade restrictions", "Commodity price changes",
                      "Currency fluctuations", "Geopolitical developments", "Government economic policies"]},
            "deal_materiality_thresholds_pct_revenue": [1, 3, 5, 10],
        },
        "stage2": {
            "company_rubric": _weights("S2_company_rubric") or {},
            "event_rubric": _weights("S2_event_rubric") or {},
            "bands": {"high": 80, "medium": 60},
            "matrix": _records("S2_matrix") or [],
            "min_comparable_events": 30, "shrinkage_k": 10,
        },
        "stage3": {"risk_rubric": _weights("S3_risk_rubric") or {}, "risk_bands": {"low_max": 25, "moderate_max": 45, "elevated_max": 60},
                   "risk_matrix": _records("S3_risk_matrix") or [], "volatility_lookbacks_days": [10, 20, 30], "volatility_lookback_selected": 20},
        "stage4": {"buy_rubric": _weights("S4_buy_rubric") or {}, "buy_matrix": _records("S4_buy_matrix") or [],
                   "tiers": {"Full": 0.10, "Standard": 0.075, "Reduced": 0.05, "Limited": 0.025, "Rejected": 0.0},
                   "buy_cuts": {"full": 85, "standard": 75, "wait": 65},
                   "entry_mode": "first", "engineering_test_cap_usd": 2500.0},
        "stage5": {"exit_rubric": _weights("S5_exit_rubric") or {}, "exit_matrix": _records("S5_exit_matrix") or [],
                   "exit_bands": {"sell": 80, "reassess": 60, "monitor": 40},
                   "strategies": {"A": {"target": .01, "stop": .005}, "B": {"target": .015, "stop": .01}, "C": {"target": .02, "stop": .01},
                                  "D": {"target": .02, "stop": .015}, "E": {"target": .03, "stop": .02}, "F": {"target": .04, "stop": .02}},
                   "selected_strategy": "C", "max_hold_trading_days": 3},
        "safety": dict(SAFETY_LOCKED),
    }
    return cfg


# ------------------------------------------------------------------------------------------ validation
def validate(cfg: dict) -> list:
    """Returns a list of error strings (empty = valid)."""
    errs = []
    def get(path):
        cur = cfg
        for p in path.split("."):
            cur = cur.get(p) if isinstance(cur, dict) else None
        return cur
    for k in RUBRIC_KEYS:
        w = get(k)
        if not w:
            errs.append(f"{k}: missing"); continue
        if any((not isinstance(v, (int, float))) or v < 0 for v in w.values()):
            errs.append(f"{k}: weights must be non-negative numbers")
        elif abs(sum(w.values()) - 1.0) > 1e-6:
            errs.append(f"{k}: weights sum to {sum(w.values()):.4f}, must equal 1.0")
    b = get("stage2.bands") or {}
    if not (0 <= b.get("medium", -1) < b.get("high", -1) <= 100):
        errs.append("stage2.bands: need 0 <= medium < high <= 100")
    rb = get("stage3.risk_bands") or {}
    if not (0 < rb.get("low_max", -1) < rb.get("moderate_max", -1) < rb.get("elevated_max", -1) <= 100):
        errs.append("stage3.risk_bands must be strictly increasing within 0-100")
    t = get("stage4.tiers") or {}
    if not (t.get("Full", 0) >= t.get("Standard", 0) >= t.get("Reduced", 0) >= t.get("Limited", 0) >= 0):
        errs.append("stage4.tiers must be non-increasing and non-negative")
    if t.get("Full", 0) > SAFETY_LOCKED["max_single_stock_pct"]:
        errs.append("stage4.tiers.Full exceeds the locked single-stock limit")
    bc = get("stage4.buy_cuts") or {}
    if not (bc.get("wait", -1) < bc.get("standard", -1) < bc.get("full", -1) <= 100):
        errs.append("stage4.buy_cuts must satisfy wait < standard < full <= 100")
    eb = get("stage5.exit_bands") or {}
    if not (eb.get("monitor", -1) < eb.get("reassess", -1) < eb.get("sell", -1) <= 100):
        errs.append("stage5.exit_bands must satisfy monitor < reassess < sell <= 100")
    s5 = get("stage5.strategies") or {}
    sel = get("stage5.selected_strategy")
    if sel not in s5:
        errs.append("stage5.selected_strategy not found in strategies")
    for name, v in s5.items():
        if not (0 < v.get("stop", 0) < v.get("target", 0) <= 0.2):
            errs.append(f"stage5.strategies.{name}: need 0 < stop < target <= 20%")
    if get("stage5.max_hold_trading_days") != SAFETY_LOCKED["max_hold_trading_days"]:
        errs.append("stage5.max_hold_trading_days is a locked safety value (3)")
    if get("safety") != SAFETY_LOCKED:
        diff = {k: (get("safety") or {}).get(k) for k in SAFETY_LOCKED if (get("safety") or {}).get(k) != SAFETY_LOCKED[k]}
        errs.append(f"safety rules are locked and cannot be changed through the Master Brain (differs: {sorted(diff)})")
    return errs


# ------------------------------------------------------------------------------------------ versioning
def _log(actor, action, version, detail=""):
    store.ex("INSERT INTO change_log(ts,actor,action,version,detail) VALUES(?,?,?,?,?)", (store.now(), actor, action, version, detail))


def ensure_initialised() -> None:
    if not store.q("SELECT 1 FROM config_versions LIMIT 1"):
        cfg = default_config()
        errs = validate(cfg)
        if errs:
            raise RuntimeError(f"default configuration is invalid: {errs}")
        store.ex("INSERT INTO config_versions(version,status,created_at,author,note,body) VALUES(1,'active',?,?,?,?)",
                 (store.now(), "system", "Initial version imported from Anchorline_rubrics_and_matrices.xlsx (original rules)", json.dumps(cfg)))
        _log("system", "initialise", 1, "original rules from workbook")


def active() -> dict:
    ensure_initialised()
    r = store.q("SELECT version, body FROM config_versions WHERE status='active' ORDER BY version DESC LIMIT 1")[0]
    cfg = json.loads(r["body"]); cfg["_version"] = r["version"]
    return cfg


def versions() -> list:
    ensure_initialised()
    return store.q("SELECT id, version, status, created_at, author, note FROM config_versions ORDER BY version DESC")


def get_version(v: int) -> dict:
    r = store.q("SELECT body FROM config_versions WHERE version=?", (v,))
    if not r:
        raise KeyError(f"version {v} not found")
    return json.loads(r[0]["body"])


def save_draft(cfg: dict, author="user", note="") -> int:
    ensure_initialised()
    cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    nv = store.q("SELECT COALESCE(MAX(version),0)+1 AS n FROM config_versions")[0]["n"]
    store.ex("INSERT INTO config_versions(version,status,created_at,author,note,body) VALUES(?,?,?,?,?,?)",
             (nv, "draft", store.now(), author, note, json.dumps(cfg)))
    _log(author, "save_draft", nv, note)
    return nv


def activate(v: int, author="user") -> dict:
    """Validates, then atomically archives the current active version and activates v."""
    cfg = get_version(v)
    errs = validate(cfg)
    if errs:
        _log(author, "activation_refused", v, "; ".join(errs))
        raise ValueError(errs)
    with store.tx() as c:
        c.execute("UPDATE config_versions SET status='archived' WHERE status='active'")
        c.execute("UPDATE config_versions SET status='active' WHERE version=?", (v,))
    _log(author, "activate", v)
    return active()


def rollback(to_version: int, author="user") -> int:
    """Creates a NEW version copying an older one, then activates it (history is never rewritten)."""
    cfg = get_version(to_version)
    nv = save_draft(cfg, author, f"rollback to version {to_version}")
    activate(nv, author)
    _log(author, "rollback", nv, f"restored version {to_version}")
    return nv


def diff(a: int, b: int) -> list:
    A, B = get_version(a), get_version(b)
    out = []
    def walk(x, y, path=""):
        keys = set(x or {}) | set(y or {}) if isinstance(x, dict) or isinstance(y, dict) else set()
        if keys:
            for k in sorted(keys):
                walk((x or {}).get(k) if isinstance(x, dict) else None, (y or {}).get(k) if isinstance(y, dict) else None, f"{path}.{k}" if path else k)
        elif x != y:
            out.append({"path": path, "from": x, "to": y})
    walk(A, B)
    return out


def change_log(limit=200) -> list:
    return store.q("SELECT * FROM change_log ORDER BY id DESC LIMIT ?", (limit,))


def export_xlsx(cfg: dict, path) -> str:
    rows = []
    def walk(x, p=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{p}.{k}" if p else k)
        else:
            rows.append({"path": p, "value": json.dumps(x) if isinstance(x, list) else x})
    walk({k: v for k, v in cfg.items() if not k.startswith("_")})
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        pd.DataFrame(rows).to_excel(xw, sheet_name="config", index=False)
    return str(path)
