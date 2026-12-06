"""Item 91 — measure the touch targets and the narrow-screen overflow.

Boots the real app on a throwaway sqlite database, signs in as an admin, and
reads the browser's own boxes at 390/768/1024/1280 with Chromium. Nothing here
guesses a size: every number in the output came from getBoundingClientRect.

    .venv/bin/python scripts/measure_touch.py --label after --out /tmp/touch_after.json
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = "/tmp/touch_measure.db"
WIDTHS = [390, 768, 1024, 1280]
ADMIN_EMAIL = "touch-admin@zuhoor.dev"

# page key -> path (filled with the project id at run time)
PAGES = {
    "landing": "/landing",
    "admin": "/admin",
    "audit": "/admin/audit",
    "project": "/projects/{pid}",
    "issues": "/projects/{pid}/issues",
}

# the 11 defects from the live measurement (parent, 2026-12-06 17:55)
CHECKS = [
    ("logo", "landing", "header .logo, .topbar .brand"),
    ("logo", "project", ".topbar .brand"),
    ("lang", "landing", "header .acts .btn.lang, .topbar nav a.lang"),
    ("lang", "project", ".topbar nav a.lang"),
    ("logo_zx", "issues", ".zx .top .brand"),
    ("lang_zx", "issues", ".zx .bar-end .lang"),
    ("footer_link", "landing", "footer a"),
    ("lang_landing", "landing", "#langBtn"),
    ("admin_button", "admin", ".adm-open, .adm-chips .stat-chip"),
    ("audit_link", "audit", ".table-wrap td a"),
    ("audit_table", "audit", ".table-wrap table"),
    ("issues_filter", "issues", ".zx .chipbar"),
    ("tour_launch", "project", "#ztour-launch"),
]


def seed() -> int:
    os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
    os.environ.setdefault("SECRET_KEY", "touch-measure-secret")
    os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    sys.path.insert(0, str(ROOT))
    import app.main  # noqa: F401  (creates the tables)
    from app.db.session import SessionLocal
    from app.db.models import (AdminAudit, CrawlRun, Issue, Page, Project, User)
    from app.web import auth

    db = SessionLocal()
    user = auth.create_user(db, ADMIN_EMAIL, "Passw0rd-x", confirmed=True)
    user.is_admin = True
    user.plan = "agency"
    db.commit()

    p = Project(name="Touch Target Project", base_url="https://example.com",
                user_id=user.id, platform="generic")
    db.add(p)
    db.commit()

    run = CrawlRun(project_id=p.id, status="done", pages_count=6)
    db.add(run)
    db.commit()
    for i in range(6):
        db.add(Page(crawl_run_id=run.id, url=f"https://example.com/p{i}",
                    status_code=200, title=f"page {i}"))
    db.commit()
    pages = db.query(Page).filter_by(crawl_run_id=run.id).all()
    for i in range(40):
        db.add(Issue(crawl_run_id=run.id, page_id=pages[i % len(pages)].id,
                     check_id=f"check_{i % 7}", severity="high" if i % 3 else "critical",
                     details={"message": f"issue {i}"}))
    for i in range(30):
        db.add(AdminAudit(actor_email=ADMIN_EMAIL, action="user.update",
                          target_email=f"user{i}@example.com",
                          detail={"field": "plan", "to": "growth", "n": i}, ip="127.0.0.1"))
    db.commit()
    pid = p.id
    db.close()
    return pid


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def measure(pid: int, label: str) -> dict:
    from playwright.sync_api import sync_playwright
    import app.web.auth as auth_mod

    port = free_port()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{DB_PATH}",
               SECRET_KEY=os.environ.get("SECRET_KEY", "touch-measure-secret"),
               ENCRYPTION_KEY=os.environ.get("ENCRYPTION_KEY",
                                             "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8="))
    srv = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "uvicorn",
                            "app.main:app", "--host", "127.0.0.1",
                            "--port", str(port), "--log-level", "warning"],
                           cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("server did not start")

        session = auth_mod._signer().dumps({"u": ADMIN_EMAIL})
        out: dict = {"label": label, "widths": {}, "checks": {}}
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for width in WIDTHS:
                ctx = browser.new_context(viewport={"width": width, "height": 900},
                                          device_scale_factor=1)
                ctx.add_cookies([{"name": "sa_session", "value": session,
                                  "domain": "127.0.0.1", "path": "/"}])
                page = ctx.new_page()
                per_width = {}
                for key, path in PAGES.items():
                    url = base + path.format(pid=pid)
                    page.goto(url, wait_until="load")
                    page.wait_for_timeout(400)
                    doc = page.evaluate("""() => ({
                        scrollW: document.documentElement.scrollWidth,
                        innerW: window.innerWidth,
                        small: [...document.querySelectorAll('body *')].filter(e => {
                            if (!e.textContent || !e.textContent.trim()) return false;
                            if (e.children.length) return false;
                            const fs = parseFloat(getComputedStyle(e).fontSize);
                            return fs > 0 && fs < 12;
                        }).length,
                        smallSel: [...new Set([...document.querySelectorAll('body *')].filter(e => {
                            if (!e.textContent || !e.textContent.trim()) return false;
                            if (e.children.length) return false;
                            const fs = parseFloat(getComputedStyle(e).fontSize);
                            return fs > 0 && fs < 12;
                        }).map(e => e.tagName.toLowerCase() + '.' + (e.className || '').toString().split(' ')[0] + '<' + e.parentElement.tagName.toLowerCase() + '.' + (e.parentElement.className || '').toString().split(' ')[0]))]
                    })""")
                    boxes = {}
                    for name, pkey, sel in CHECKS:
                        if pkey != key:
                            continue
                        boxes[name] = page.evaluate("""(sel) => [...document.querySelectorAll(sel)]
                            .map(e => { const r = e.getBoundingClientRect();
                                        return {w: Math.round(r.width), h: Math.round(r.height)}; })
                            .slice(0, 3)""", sel)
                    per_width[key] = {"doc": doc, "boxes": boxes}
                out["widths"][width] = per_width
                ctx.close()
            browser.close()
        return out
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="after")
    ap.add_argument("--out", default="/tmp/touch_measure.json")
    a = ap.parse_args()
    pid = seed()
    data = measure(pid, a.label)
    Path(a.out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n== {a.label} ==")
    for width, pages in data["widths"].items():
        for pkey, info in pages.items():
            d = info["doc"]
            flag = "" if d["scrollW"] <= d["innerW"] else f"  OVERFLOW {d['scrollW']}>{d['innerW']}"
            if info["boxes"] or flag or d["small"]:
                print(f"{width} {pkey}: scrollW={d['scrollW']} innerW={d['innerW']}{flag} small_text={d['small']}")
            for name, boxes in info["boxes"].items():
                print(f"   {name}: {boxes}")


if __name__ == "__main__":
    main()
