"""Knowledge-base retrieval (KB plan, step 2).

One endpoint the app and the assistant ask: given a question or a page's text,
which sourced rules bear on it. Read-only, and signed-in only: the corpus is
what the product is worth, not public reference data.

    POST /kb/ask    {"query": "...", "k": 8, "layer": "technical",
                     "failed_checks": ["title_missing", ...]}
    POST /kb/recommendations  {"failed_checks": ["title_missing", ...]}
    GET  /kb/stats
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.kb import store
from . import auth

router = APIRouter()

_MAX_K = 50


def _denied(request: Request):
    if not auth.current_user(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return None


@router.post("/kb/ask")
async def kb_ask(request: Request):
    denied = _denied(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - a bad body is a 400, not a 500
        body = {}
    if not isinstance(body, dict):
        body = {}
    query = str(body.get("query") or body.get("q") or "").strip()
    if not query:
        return JSONResponse({"error": "query_required"}, status_code=400)
    try:
        k = int(body.get("k") or 8)
    except (TypeError, ValueError):
        k = 8
    k = max(1, min(_MAX_K, k))
    layer = body.get("layer") or None
    # The gate: when the caller is building a recommendation for an audit, it
    # passes the check ids that failed in that audit and only the rules those
    # checks measure come back. A rule nobody measured is not a finding.
    failed = body.get("failed_checks")
    failed_checks = ({str(c) for c in failed if c} if isinstance(failed, list) else None)
    results = store.ask(query, k=k, layer=layer, failed_checks=failed_checks)
    return JSONResponse({"query": query, "count": len(results),
                         "gated": failed_checks is not None, "results": results})


@router.post("/kb/recommendations")
async def kb_recommendations(request: Request):
    """The sourced rules behind the checks that actually failed in one audit.

    This is the recommendation surface. It takes failed check ids and nothing
    else: a rule whose check did not fail cannot be read into the answer, and a
    rule with no check attached is never returned.
    """
    denied = _denied(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - a bad body is a 400, not a 500
        body = {}
    failed = body.get("failed_checks") if isinstance(body, dict) else None
    if not isinstance(failed, list) or not failed:
        return JSONResponse({"error": "failed_checks_required"}, status_code=400)
    rules = store.rules_for_failures(failed)
    return JSONResponse({"failed_checks": sorted({str(c) for c in failed if c}),
                         "count": len(rules), "rules": rules})


@router.get("/kb/stats")
def kb_stats(request: Request):
    denied = _denied(request)
    if denied:
        return denied
    return JSONResponse(store.stats())
