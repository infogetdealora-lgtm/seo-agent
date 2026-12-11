"""The speed and performance page: PageSpeed Insights, mobile and desktop.

Results are stored per URL and strategy with their date, so the page can show
the previous run of the same URL next to the new one. Runs go through the
speed queue (app/core/pagespeed_queue.py) and are executed by the worker.
"""
import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import i18n
from app.db.models import AppSetting, PageSpeedResult
from app.db.session import get_db
from app.core.crypto import encrypt_secret
from .routes import ctx, lang_of, owned_project, require_user

router = APIRouter()


def _key_saved(db) -> bool:
    row = db.get(AppSetting, "pagespeed_api_key")
    return bool(row is not None and row.value)


def _history(db, project_id: int, url: str, strategy: str, limit: int = 10):
    return (db.query(PageSpeedResult)
            .filter(PageSpeedResult.project_id == project_id,
                    PageSpeedResult.url == url,
                    PageSpeedResult.strategy == strategy,
                    PageSpeedResult.status == "done")
            .order_by(PageSpeedResult.id.desc()).limit(limit).all())


def _delta(now, before, name):
    """Score delta: whole points, always signed ("+5", "0", "-3")."""
    a = (now or {}).get(name)
    b = (before or {}).get(name)
    if a is None or b is None:
        return ""
    d = a - b
    return ("+" if d > 0 else "") + str(d)


# The stored numeric value of a metric is milliseconds for the timings and a
# bare ratio for CLS, while the page shows "2.3 s", "200 ms" or "0.116". A delta
# printed straight from the stored number said "+381.5" next to "2.3 s" (and
# "+0.1163481794752997" for CLS) - the unit and the rounding of the value column
# are the only correct frame for the difference (parent, 2026-12-11).
_METRIC_UNITS = (
    ("ms", 1.0, 0),        # displayed as whole milliseconds
    ("s", 1000.0, 1),      # displayed as one decimal of a second
)


def _display_unit(display: str):
    """(suffix, divisor from stored value, decimals) taken from what is shown."""
    text = (display or "").strip()
    for suffix, divisor, decimals in _METRIC_UNITS:
        if text.endswith(suffix):
            return suffix, divisor, decimals
    return "", 1.0, 3      # unitless (CLS): three decimals


def _metric_delta(now_metrics, before_metrics, name) -> str:
    """The difference between two runs of one metric, in the unit on screen."""
    current = (now_metrics or {}).get(name) or {}
    previous = (before_metrics or {}).get(name) or {}
    a, b = current.get("value"), previous.get("value")
    if a is None or b is None:
        return ""
    unit, divisor, decimals = _display_unit(current.get("display"))
    d = (a - b) / divisor
    if abs(d) < 0.5 * (10 ** -decimals):     # same number once rounded: no change
        return f"{0:.{decimals}f}" + (f" {unit}" if unit else "")
    sign = "+" if d > 0 else "-"
    return sign + f"{abs(d):.{decimals}f}" + (f" {unit}" if unit else "")


@router.get("/projects/{pid}/speed", response_class=HTMLResponse)
def speed_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    url = (request.query_params.get("url") or project.base_url or "").strip()
    strategy = "desktop" if request.query_params.get("strategy") == "desktop" else "mobile"
    runs = _history(db, project.id, url, strategy)
    latest = runs[0] if runs else None
    before = runs[1] if len(runs) > 1 else None
    pending = (db.query(PageSpeedResult)
               .filter(PageSpeedResult.project_id == project.id,
                       PageSpeedResult.status.in_(("queued", "running")))
               .order_by(PageSpeedResult.id.desc()).first())
    last_failed = (db.query(PageSpeedResult)
                   .filter(PageSpeedResult.project_id == project.id,
                           PageSpeedResult.url == url,
                           PageSpeedResult.strategy == strategy,
                           PageSpeedResult.status == "failed")
                   .order_by(PageSpeedResult.id.desc()).first())
    if last_failed is not None and latest is not None and last_failed.id < latest.id:
        last_failed = None  # an older failure is history, not the current state
    from app.main import templates
    return templates.TemplateResponse(request, "speed.html", ctx(
        request, db, project=project, url=url, strategy=strategy,
        latest=latest, before=before, runs=runs, pending=pending,
        last_failed=last_failed,
        key_saved=_key_saved(db),
        delta=lambda n: _delta(latest.scores if latest else None,
                               before.scores if before else None, n),
        delta_metric=lambda n: _metric_delta(
            (latest.metrics if latest else {}) or {},
            (before.metrics if before else {}) or {}, n),
        done=request.query_params.get("done"),
        err=request.query_params.get("err"),
        page_title=i18n.t("speed.title", lang_of(request))))


@router.post("/projects/{pid}/speed/run")
def speed_run(request: Request, pid: int, db: Session = Depends(get_db),
              url: str = Form(""), strategy: str = Form("mobile")):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    target = (url or project.base_url or "").strip()[:1000]
    if not target.startswith(("http://", "https://")):
        return RedirectResponse(f"/projects/{pid}/speed?err=bad_url", status_code=303)
    if not _key_saved(db):
        return RedirectResponse(f"/projects/{pid}/speed?err=no_key&url={target}", status_code=303)
    from app.core import pagespeed_queue as pq
    pq.enqueue(db, project.id, target, strategy)
    # Wake the worker the same way a crawl does; it polls anyway. The speed key
    # is decrypted here (this service holds ENCRYPTION_KEY) and handed to the
    # worker inside the wake call, so the worker needs no key of its own.
    try:
        from app.config import get_settings
        from app.core.crawler import queue as _cq
        from app.core.crypto import decrypt_secret
        payload = None
        setting = db.get(AppSetting, "pagespeed_api_key")
        if setting is not None and setting.value:
            try:
                plain = decrypt_secret(setting.value)
            except Exception:  # noqa: BLE001 - a bad key must not block the queue
                plain = ""
            if plain:
                payload = {"speed_key": plain}
        _cq.wake_async(getattr(get_settings(), "worker_url", "") or "",
                       getattr(get_settings(), "worker_secret", "") or "",
                       payload)
    except Exception:  # noqa: BLE001 - the poller picks it up regardless
        pass
    return RedirectResponse(
        f"/projects/{pid}/speed?done=1&strategy={strategy}&url={target}", status_code=303)


@router.post("/projects/{pid}/speed/key")
def speed_key(request: Request, pid: int, db: Session = Depends(get_db),
              key: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    value = (key or "").strip()
    row = db.get(AppSetting, "pagespeed_api_key")
    if row is None:
        row = AppSetting(key="pagespeed_api_key")
        db.add(row)
    row.value = encrypt_secret(value) if value else ""
    row.updated_at = dt.datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/projects/{pid}/speed?done=key", status_code=303)
