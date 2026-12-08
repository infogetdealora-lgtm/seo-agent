"""Free image compression (و-36): on our own server, one image at a time.

The monthly cap is the plan feature `img_compress` (free 20, paid plans a
higher number that is never printed to a customer). Nothing here stores the
file: the original is read, compressed in memory, and handed straight back.
"""
import datetime as dt

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import imaging
from app.db.models import ImageCompress
from app.db.session import get_db
from . import auth
from .routes import plan_limits, require_user

router = APIRouter()
MAX_UPLOAD = 8 * 1024 * 1024


def _month() -> str:
    return dt.datetime.utcnow().strftime("%Y-%m")


def _used(db: Session, user_id: int, month: str) -> int:
    return (db.query(func.count(ImageCompress.id))
            .filter(ImageCompress.user_id == user_id,
                    ImageCompress.month == month).scalar() or 0)


def _limit(user):
    """The monthly cap from the plans table; None means no cap set."""
    value = plan_limits(user).get("img_compress")
    return None if value is None else int(value)


@router.get("/tools/compress", response_class=HTMLResponse)
def compress_page(request: Request, db: Session = Depends(get_db)):
    """The free image tool: how many are left this month, and the form."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from .routes import ctx
    user = auth.current_user_obj(request, db)
    return templates.TemplateResponse(
        request, "tools_compress.html",
        ctx(request, db, used=_used(db, user.id, _month()), limit=_limit(user),
            result=request.query_params.get("r", ""),
            page_title="ضغط الصور"))


@router.get("/tools/compress/status")
def compress_status(request: Request, db: Session = Depends(get_db)):
    """The same numbers as JSON, for tests and for a future client."""
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    limit = _limit(user)
    used = _used(db, user.id, _month())
    return JSONResponse({"month": _month(), "used": used, "limit": limit,
                         "left": None if limit is None else max(0, limit - used)})


@router.post("/tools/compress")
async def compress_one(request: Request, db: Session = Depends(get_db),
                       file: UploadFile = File(None)):
    """Compress one image and return it. The original is never changed."""
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    limit = _limit(user)
    if limit is not None and _used(db, user.id, _month()) >= limit:
        return RedirectResponse("/tools/compress?r=limit", status_code=303)
    if file is None:
        return RedirectResponse("/tools/compress?r=nofile", status_code=303)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        return RedirectResponse("/tools/compress?r=too_big", status_code=303)
    try:
        out, mime, info = imaging.compress(raw)
    except Exception:  # noqa: BLE001 - a broken file is an answer, not a crash
        return RedirectResponse("/tools/compress?r=bad", status_code=303)
    db.add(ImageCompress(user_id=user.id, month=_month(),
                         in_bytes=info["in_bytes"], out_bytes=info["out_bytes"],
                         created_at=dt.datetime.utcnow()))
    db.commit()
    stem = (file.filename or "image").rsplit(".", 1)[0][:80] or "image"
    name = f"{stem}-small.{info['ext']}"
    return Response(content=out, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
        "X-Original-Bytes": str(info["in_bytes"]),
        "X-Compressed-Bytes": str(info["out_bytes"]),
    })
