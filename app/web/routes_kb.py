"""Knowledge-base retrieval (KB plan, step 2).

One endpoint the app and the assistant ask: given a question or a page's text,
which sourced rules bear on it. Read-only, and signed-in only: the corpus is
what the product is worth, not public reference data.

    POST /kb/ask    {"query": "...", "k": 8, "layer": "technical"}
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
    results = store.ask(query, k=k, layer=layer)
    return JSONResponse({"query": query, "count": len(results), "results": results})


@router.get("/kb/stats")
def kb_stats(request: Request):
    denied = _denied(request)
    if denied:
        return denied
    return JSONResponse(store.stats())
