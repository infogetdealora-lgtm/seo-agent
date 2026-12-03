"""Weekly published-code audit runner (parent-approved design, 2026-12-03).

Same shape as the weekly crawl: a background thread, a run row with a
heartbeat, the existing watchdog pattern, and per-project isolation so one
bad page cannot take the whole run down.

Scope is the client's own coupon site. The audit is read-only against the
site and polite by construction: one request per page, one per /go/ link,
one liveness probe per store, spaced by settings.
"""
import datetime as dt
import threading
import time
from urllib.parse import urljoin, urlparse

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import (CodeCheck, CodeCheckRun, CodePage, CouponCode,
                           Project, User)
from ..heartbeat import progress, run_heartbeat
from . import checks, collect, evidence, report

STALE_RUNNING_HOURS = 3
STALLED_MINUTES = 2
_job_lock = threading.Lock()


def _own_hosts(project) -> set:
    host = (urlparse(project.base_url or "").hostname or "").lower()
    hosts = {host} if host else set()
    if host.startswith("www."):
        hosts.add(host[4:])
    else:
        hosts.add("www." + host)
    return hosts


def _store_key(name: str) -> str:
    return " ".join((name or "").split()).strip().lower()


def fail_stalled_code_runs(session: Session,
                           max_idle_minutes: int = STALLED_MINUTES) -> int:
    """A run whose heartbeat went quiet cannot finish: mark it failed."""
    from sqlalchemy import func
    cutoff = dt.datetime.utcnow() - dt.timedelta(minutes=max_idle_minutes)
    stalled = (session.query(CodeCheckRun)
               .filter(CodeCheckRun.status == "running",
                       func.coalesce(CodeCheckRun.last_activity_at,
                                     CodeCheckRun.started_at) < cutoff)
               .all())
    for run in stalled:
        run.status = "failed"
        run.error = "__interrupted__"
        run.finished_at = dt.datetime.utcnow()
    if stalled:
        session.commit()
    return len(stalled)


def cleanup_stale_code_runs(session: Session,
                            stale_hours: int = STALE_RUNNING_HOURS) -> int:
    cutoff = dt.datetime.utcnow() - dt.timedelta(hours=stale_hours)
    stale = (session.query(CodeCheckRun)
             .filter(CodeCheckRun.status == "running",
                     CodeCheckRun.started_at < cutoff).all())
    for run in stale:
        run.status = "failed"
        run.error = "__interrupted__"
        run.finished_at = dt.datetime.utcnow()
    if stale:
        session.commit()
    return len(stale)


def _upsert_page(session, project_id, url, lang, store_name, res, rows_found,
                 page_date, status, now) -> CodePage:
    page = (session.query(CodePage)
            .filter_by(project_id=project_id, url=url).one_or_none())
    if page is None:
        page = CodePage(project_id=project_id, url=url, first_seen_at=now)
        session.add(page)
    page.lang = lang
    page.store_name = store_name or page.store_name or ""
    page.http_status = res.get("status")
    page.page_updated_at = (dt.datetime.combine(page_date, dt.time())
                            if page_date else None)
    page.status = status
    page.last_checked_at = now
    session.flush()
    return page


def run_code_audit(session: Session, project, run: CodeCheckRun,
                   our_delay: float = None, store_delay: float = None,
                   max_store_probes: int = None, client=None) -> dict:
    """Audit every published code of one project. Returns the digest."""
    s = get_settings()
    our_delay = s.code_audit_our_delay_s if our_delay is None else our_delay
    store_delay = s.code_audit_store_delay_s if store_delay is None else store_delay
    max_store_probes = (s.code_audit_max_store_probes
                        if max_store_probes is None else max_store_probes)
    own = _own_hosts(project)
    now = dt.datetime.utcnow()
    client = client or checks.make_client()
    try:
        index = checks.fetch_page(client, urljoin(project.base_url, "/sitemap.xml"))
        sitemap_url = collect.store_sitemap_url(project.base_url, index.get("html", ""))
        if our_delay:
            time.sleep(our_delay)
        smap = checks.fetch_page(client, sitemap_url)
        page_urls = collect.store_page_urls(smap.get("html", ""))
        if not page_urls:
            raise RuntimeError("no_store_pages")

        by_code: dict = {}
        store_probes: dict = {}
        link_cache: dict = {}
        pages: dict = {}
        page_html: dict = {}

        for url in page_urls:
            progress(run.id)
            lang = collect.lang_of_url(url, project.base_url)
            res = checks.fetch_page(client, url)
            html = res.get("html") or ""
            data = collect.extract_occurrences(html, url, project.base_url) if html else {
                "store_name": "", "lang": lang, "page_updated_text": "",
                "occurrences": [], "deal_rows": 0}
            page_date = evidence.parse_page_updated(data.get("page_updated_text", ""))
            status = checks.page_verdict(res, len(data["occurrences"]),
                                        noindex=checks.meta_noindex(html))
            page = _upsert_page(session, project.id, url, lang,
                                data.get("store_name", ""), res,
                                len(data["occurrences"]), page_date, status, now)
            pages[url] = (page, status)
            page_html[url] = html
            run.pages_checked = (run.pages_checked or 0) + 1
            proofs = collect.proof_dates(html)
            for occ in data["occurrences"]:
                key = (_store_key(occ["store_name"]), occ["code"].strip().upper())
                rec = by_code.get(key)
                if rec is None:
                    rec = by_code[key] = {"store_name": occ["store_name"],
                                          "code": occ["code"], "occ": []}
                rec["occ"].append({
                    "page": page, "status": status, "lang": lang,
                    "go_url": occ["go_url"], "terms_state": occ["terms_state"],
                    "proof_date": proofs.get(occ["code"].strip().upper()),
                    "page_date": page_date,
                })
            if our_delay:
                time.sleep(our_delay)

        # The homepage publishes a featured code; it is a source of codes only,
        # never a page verdict (a homepage redesign must not raise alarms).
        home = checks.fetch_page(client, project.base_url)
        home_html = home.get("html") or ""
        if home_html:
            home_data = collect.extract_occurrences(home_html, project.base_url,
                                                    project.base_url)
            home_proofs = collect.proof_dates(home_html)
            home_date = evidence.parse_page_updated(home_data.get("page_updated_text", ""))
            for occ in home_data["occurrences"]:
                key = (_store_key(occ["store_name"]), occ["code"].strip().upper())
                if key in by_code:
                    continue
                page = _upsert_page(session, project.id, project.base_url, "ar",
                                    occ["store_name"], home, 1, home_date, "ok", now)
                page_html[project.base_url] = home_html
                by_code[key] = {"store_name": occ["store_name"], "code": occ["code"],
                                "occ": [{"page": page, "status": "ok", "lang": "ar",
                                         "go_url": occ["go_url"],
                                         "terms_state": occ["terms_state"],
                                         "proof_date": home_proofs.get(occ["code"].strip().upper()),
                                         "page_date": home_date}]}

        checked = []
        for key, rec in by_code.items():
            progress(run.id)
            code = (session.query(CouponCode)
                    .filter_by(project_id=project.id, store_key=key[0],
                               code_norm=key[1]).one_or_none())
            if code is None:
                code = CouponCode(project_id=project.id, store_key=key[0],
                                  code_norm=key[1], code=rec["code"],
                                  first_seen_at=now)
                session.add(code)
                session.flush()
            code.store_name = rec["store_name"] or code.store_name
            code.code = rec["code"] or code.code
            code.last_seen_at = now
            code.last_checked_at = now
            code.state = "active"

            proof = max((o["proof_date"] for o in rec["occ"] if o["proof_date"]),
                        default=None)
            page_date = max((o["page_date"] for o in rec["occ"] if o["page_date"]),
                            default=None)
            tier, when = evidence.tier_for(proof, page_date)
            code.evidence_tier, code.evidence_date = tier, (
                dt.datetime.combine(when, dt.time()) if when else None)
            terms = [o["terms_state"] for o in rec["occ"]]
            code.terms_state = ("specific" if "specific" in terms
                                else ("generic" if "generic" in terms else "none"))

            for o in rec["occ"]:
                go = o["go_url"]
                if go not in link_cache:
                    link_cache[go] = checks.check_link(
                        client, go, own, expected_host=code.expected_host or "")
                    if our_delay:
                        time.sleep(our_delay)
                link = link_cache[go]
                if link["ok"] and link["host"] and not code.expected_host:
                    code.expected_host = link["host"]
                host = link["host"]
                store_ok = True
                if link["ok"] and host:
                    if host not in store_probes and len(store_probes) < max_store_probes:
                        store_probes[host] = checks.check_store(client, host)
                        if store_delay:
                            time.sleep(store_delay)
                    store_ok = store_probes.get(host, {}).get("ok", True)

                # text is checked against the HTML this page was read from
                html = page_html.get(o["page"].url, "")
                text_ok = checks.code_is_text(html, rec["code"]) if html else False

                age = evidence.age_days(when, now.date()) if when else None
                if o["status"] != "ok":
                    verdict = "missing"
                elif not text_ok:
                    verdict = "not_text"
                elif not link["ok"] or not store_ok:
                    verdict = "broken"
                elif age is not None and age > evidence.STALE_DAYS:
                    verdict = "stale"
                else:
                    verdict = "ok"
                chk = CodeCheck(
                    run_id=run.id, code_id=code.id, page_id=o["page"].id,
                    lang=o["lang"], page_ok=(o["status"] == "ok"),
                    code_is_text=bool(text_ok), terms_state=o["terms_state"],
                    evidence_tier=tier,
                    evidence_date=(dt.datetime.combine(when, dt.time()) if when else None),
                    evidence_age_days=age, link_ok=link["ok"],
                    link_status=link.get("status"), link_host=host,
                    link_verdict=link["verdict"], go_url=go, verdict=verdict,
                    detail={"store_ok": store_ok,
                            "store_status": store_probes.get(host, {}).get("status")},
                    checked_at=now)
                session.add(chk)
                checked.append((chk, code))
            run.codes_checked = (run.codes_checked or 0) + 1

        # A code that was live last week and is gone from every page now.
        seen = {c.id for _chk, c in checked}
        gone = (session.query(CouponCode)
                .filter(CouponCode.project_id == project.id,
                        CouponCode.state == "active").all())
        for code in gone:
            if code.id in seen:
                continue
            code.state = "missing"
            chk = CodeCheck(run_id=run.id, code_id=code.id, lang="ar",
                            page_ok=False, code_is_text=False, link_ok=False,
                            verdict="missing", checked_at=now,
                            detail={"reason": "not_on_any_page"})
            session.add(chk)
            checked.append((chk, code))

        session.flush()
        run.alerts_created = report.create_alerts(session, project.id, checked, now)
        run.status = "done"
        run.finished_at = dt.datetime.utcnow()
        run.last_activity_at = dt.datetime.utcnow()
        session.commit()
        return report.build_digest(session, project, run)
    finally:
        client.close()


def weekly_code_audit_all(session_factory) -> dict:
    """Run the audit for every configured project, sequentially."""
    if not _job_lock.acquire(blocking=False):
        return {"_job": "skipped_overlap"}
    try:
        s = get_settings()
        wanted = {int(x) for x in (s.code_audit_project_ids or "").split(",")
                  if x.strip().isdigit()}
        results: dict = {}
        session: Session = session_factory()
        try:
            cleanup_stale_code_runs(session)
            rows = (session.query(Project, User)
                    .outerjoin(User, Project.user_id == User.id)
                    .filter(Project.id.in_(wanted)).all() if wanted else [])
        finally:
            session.close()
        for project, user in rows:
            if user is None or not user.is_active or not user.email_confirmed:
                results[project.id] = "skipped_user"
                continue
            session = session_factory()
            try:
                running = (session.query(CodeCheckRun)
                           .filter_by(project_id=project.id, status="running")
                           .first())
                if running:
                    results[project.id] = "skipped_running"
                    continue
                run = CodeCheckRun(project_id=project.id)
                session.add(run)
                session.commit()
                with run_heartbeat(run.id):
                    run_code_audit(session, project, run)
                results[project.id] = run.status
            except Exception as e:
                from ..errors import safe_error
                safe_error(e, "weekly code audit")
                session.rollback()
                try:
                    run = (session.query(CodeCheckRun)
                           .filter_by(project_id=project.id)
                           .order_by(CodeCheckRun.id.desc()).first())
                    if run and run.status == "running":
                        run.status = "failed"
                        run.error = "audit_error"
                        run.finished_at = dt.datetime.utcnow()
                        session.commit()
                except Exception:
                    session.rollback()
                results[project.id] = "error"
            finally:
                session.close()
        return results
    finally:
        _job_lock.release()
