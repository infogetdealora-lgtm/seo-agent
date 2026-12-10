"""POST /internal/crawl-tick - one small bite of a crawl that is already running.

Render Free sleeps a service after 15 minutes without inbound traffic, and the
crawl runs in a daemon thread inside the web process; the sleep kills that
thread with no traceback. The tick turns one long job into many short ones: it
resumes the run, crawls a few pages, saves the frontier, and returns. The body
lives in app/core/crawler/tick.py so the in-process auto-tick
(app/core/crawler/autotick.py) runs exactly the same slice.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db

router = APIRouter()


def _secret_ok(given: str | None) -> bool:
    want = (getattr(get_settings(), "worker_secret", "") or "").strip()
    if not want:
        # No secret configured means the endpoint is not open by accident.
        return False
    return (given or "").strip() == want


@router.post("/internal/crawl-tick")
def crawl_tick(request: Request, pages: int = 8,
               run_id: int | None = None,
               x_worker_secret: str | None = Header(default=None),
               db: Session = Depends(get_db)):
    from app.core.crawler.tick import tick_once

    if not (getattr(get_settings(), "worker_secret", "") or "").strip():
        return JSONResponse({"error": "no WORKER_SECRET configured"}, status_code=503)
    if not _secret_ok(x_worker_secret):
        return JSONResponse({"error": "forbidden"}, status_code=403)

    return tick_once(db, pages=pages, run_id=run_id)
