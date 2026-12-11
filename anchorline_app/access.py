"""Role access, enforced in the backend (the browser only hides menus). Free: no identity provider; each person gets a long random link key.

ANCHORLINE_ACCESS = JSON {"<key>": {"role": "karthik"|"anand"|"family", "name": "...", "family": "<id for role family>"}}   (secret setting, never committed)
ANCHORLINE_FAMILIES = JSON {"<family id>": {"name": "...", "allocation_usd": 25000}}                                          (family allocations)
When ANCHORLINE_ACCESS is unset the app runs in OPEN mode (local use: everything visible, reported as such by /api/v2/me)."""
import json
import os

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

ROLE_PREFIXES = {
    "karthik": ("/",),
    "anand": ("/api/v2/me", "/api/v2/shell", "/api/v2/today", "/api/v2/spotlight", "/api/v2/overview", "/api/v2/portfolio", "/api/v2/reports", "/api/daily-reports"),
    "family": ("/api/v2/me", "/api/v2/shell", "/api/v2/my-portfolio"),
}


def table():
    try:
        return json.loads(os.getenv("ANCHORLINE_ACCESS") or "{}")
    except Exception:
        return {}


def families():
    try:
        return json.loads(os.getenv("ANCHORLINE_FAMILIES") or "{}")
    except Exception:
        return {}


def identify(request: Request):
    t = table()
    if not t:
        return {"role": "karthik", "name": "Open mode", "open": True}
    key = request.headers.get("x-anchorline-key") or request.query_params.get("k") or request.cookies.get("ak") or ""
    who = t.get(key)
    if not who:
        return None
    return {**who, "open": False}


def allowed(role, path):
    if path.startswith("/api/daily-reports/") and role == "anand":
        return True
    return any(path == p or path.startswith(p.rstrip("/") + "/") or p == "/" for p in ROLE_PREFIXES.get(role, ()))


async def middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)           # the page itself holds no data
    who = identify(request)
    if who is None:
        return JSONResponse({"detail": "access key required"}, status_code=401)
    if not allowed(who["role"], path):
        return JSONResponse({"detail": "your role cannot open this"}, status_code=403)
    request.state.role, request.state.who = who["role"], who
    resp = await call_next(request)
    k = request.query_params.get("k")
    if k and not who.get("open"):
        resp.set_cookie("ak", k, httponly=True, samesite="strict", secure=request.url.scheme == "https", max_age=86400 * 30)
    return resp


def family_view(who, portfolio):
    """Only the family named in the caller's own key. The family id is never read from the URL, query or body."""
    fam = (families().get(who.get("family")) or {}) if who.get("role") == "family" else {}
    if not fam:
        return {"family": who.get("family"), "allocated": None, "status": "No allocation is recorded for this family yet."}
    ratio = portfolio["value"] / portfolio["starting_capital"]
    alloc = float(fam["allocation_usd"])
    return {"family": who.get("family"), "name": fam.get("name"), "allocated": alloc, "current_value": alloc * ratio, "return_pct": ratio - 1, "drawdown": portfolio["drawdown"],
            "basis": "Pro-rata share of the pilot portfolio (simulated, Live Shadow). No other family's data is returned.", "reports": []}
