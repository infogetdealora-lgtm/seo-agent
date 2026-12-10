"""Sherif's weekly link checks (Hossam's request, 2026-12-02):

A) «رابط عربي في صفحة EN بدون permalink مطابق»: scope = pages under /en/.
   Every internal href with Arabic chars in its path is resolved:
   404/410 -> arabic_link_dead (critical-class, stored as high);
   301 -> the landing URL is the reference; 200 -> the target's canonical is
   the reference; if the EN page declares hreflang="ar" the link must equal
   it. After percent-decoding normalization, a cut/missing/different slug
   -> arabic_slug_mismatch (high).
B) «404 داخلي جديد»: EVERY internal href on any page is verified; 404/410 is
   recorded with its source page. 429/5xx/transport failures are recorded
   unverified and re-checked next run — never counted as 404 and never
   shown as an issue (parent, 2026-12-08: "unverified" rows are noise).

Both checks share ONE gentle probe pass (linkprobe) over the targets the
crawl itself never fetched: 5-10s spacing, Retry-After respected.
"""
import datetime as dt
import re
from urllib.parse import urlsplit, urlunsplit, unquote

from ..base import register, Check
from ...crawler.extract import normalize_url, is_excluded_path
from .. import linkprobe

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
MAX_ISSUES_PER_TARGET = 20   # one dead target linked everywhere must not flood
MAX_ISSUES_TOTAL = 1000      # deterministic cap; overflow noted in details
MAX_UNVERIFIED = 50          # cap on targets we remember as unverified this run


def _norm_path(u: str) -> str:
    """Percent-decoded (path, query) with trailing slash stripped."""
    s = urlsplit(unquote(u or ""))
    return urlunsplit(("", "", s.path.rstrip("/") or "/", s.query, ""))


def nkey(u: str) -> str:
    """Link/page identity: fragment dropped AND trailing slash folded (except
    the root), so /x and /x/ are ONE source/target. Without it the same page
    counted twice (crawled as /x/, linked as /x) and every verdict doubled
    (Kareem 2026-12-02)."""
    n = normalize_url(u or "")
    sp = urlsplit(n)
    path = sp.path.rstrip("/") if sp.path not in ("", "/") else sp.path
    return urlunsplit((sp.scheme, sp.netloc, path, sp.query, ""))


def _is_en(url: str) -> bool:
    p = urlsplit(url or "").path
    return p == "/en" or p.startswith("/en/")


def _has_arabic_path(u: str) -> bool:
    return bool(ARABIC_RE.search(unquote(urlsplit(u or "").path)))


def _hreflang_ar(page) -> str | None:
    for h in ((page.schema_json or {}).get("hreflangs") or []):
        if (h.get("hreflang") or "").lower() == "ar":
            return h.get("href")
    return None


def run(ctx):
    pages = [p for p in ctx.ok_pages if p.url]
    by_url: dict = {}
    for p in ctx.all_pages:
        if p.url:
            by_url.setdefault(nkey(p.url), p)
        if p.final_url:
            by_url.setdefault(nkey(p.final_url), p)

    pairs = []        # (source_page, link_as_found, normalized_link)
    en_arabic = []    # subset for check A
    probe_needed: set = set()
    probe_rep: dict = {}   # folded key -> first-seen real URL (probed as-is)
    for p in pages:
        for link in (p.internal_links or []):
            nl = nkey(link)
            pairs.append((p, link, nl))
            if nl not in by_url and not is_excluded_path(nl):
                probe_rep.setdefault(nl, normalize_url(link))
                probe_needed.add(nl)
            if _is_en(p.url) and _has_arabic_path(link):
                en_arabic.append((p, link, nl))

    settings = ctx.settings
    max_t = getattr(settings, "link_probe_max", 300) if settings else 300
    interval = getattr(settings, "link_probe_interval", 6.0) if settings else 6.0
    run_id = getattr(pages[0], "crawl_run_id", None) if pages else None

    def _hb():
        # Watchdog heartbeat during the (potentially long) probe pass: the
        # run row stays "alive" so the 10-min watchdog never kills a healthy
        # probe. Own short session; failures must never break the check.
        if run_id is None:
            return
        try:
            from app.core.heartbeat import progress as _hp
            _hp(run_id)
            from app.db.session import SessionLocal
            from app.db.models import CrawlRun
            _s = SessionLocal()
            try:
                _s.query(CrawlRun).filter_by(id=run_id).update(
                    {"last_activity_at": dt.datetime.utcnow()})
                _s.commit()
            finally:
                _s.close()
        except Exception:
            pass

    max_secs = getattr(settings, "link_probe_max_seconds", 1800) if settings else 1800
    # The runner kills this check at its own ceiling; a pass that is killed
    # returns nothing, and the other link check then probes the same targets
    # again from the first one (run 55, 2026-12-10). Stop the pass a little
    # earlier than that ceiling so it hands back what it measured.
    max_secs = max(30.0, float(max_secs) * 0.8)
    per_target_s = float(getattr(settings, "link_probe_per_target_s", 30) or 30)
    probe = (linkprobe.probe_targets({probe_rep[k] for k in probe_needed}, interval=interval,
                                     per_target_s=per_target_s,
                                     max_targets=max_t, want_canonical=True,
                                     rotate_key=run_id, heartbeat=_hb,
                                     progress=((lambda d, t: __import__('app.core.progress', fromlist=['x']).set_links(run_id, d, t)) if run_id else None),
                                     max_seconds=max_secs)
             if probe_needed else {})
    skipped = probe.pop("__skipped__", 0)

    def resolve(nl: str):
        """-> (status, reference, unverified). reference = landing URL on 3xx,
        canonical on 200 (crawl row first, probe otherwise)."""
        pg = by_url.get(nl)
        if pg is not None:
            st = pg.status_code
            ref = None
            if st and 300 <= st < 400:
                chain = pg.redirect_chain or []
                if chain and isinstance(chain[-1], dict):
                    ref = chain[-1].get("url")
            elif st == 200:
                ref = pg.canonical or pg.final_url
            return st, ref, False
        e = probe.get(probe_rep.get(nl, nl))
        if e is None:
            return None, None, True           # capped out: not verified
        if e["unverified"]:
            return None, None, True
        st = e["status"]
        ref = e["canonical"] if st == 200 else (e["final_url"] if st and 300 <= st < 400 else None)
        return st, ref, False

    out = []
    total = [0]

    def emit(check_id, severity, page, nl, link, status, expected):
        if total[0] >= MAX_ISSUES_TOTAL:
            return
        total[0] += 1
        out.append({"check_id": check_id, "severity": severity,
                    "page_id": page.id,
                    "details": {"url": nl, "source": page.url,
                                "link": link, "http_status": status,
                                "expected": expected or ""}})

    unverified_seen: set = set()
    per_target: dict = {}
    seen_pairs: set = set()   # (source page, target) emitted once per check

    # Check A: Arabic links inside /en/ pages
    dead_pairs = set()
    for p, link, nl in en_arabic:
        pk = nkey(p.url)   # /x and /x/ are stored as two Page rows
        if ("A", pk, nl) in seen_pairs:
            continue
        seen_pairs.add(("A", pk, nl))
        st, ref, unv = resolve(nl)
        if unv:
            # A link the probe could not judge is NOT a problem (parent,
            # 2026-12-08): 50 rows of "unverified" bury the real 404s and read
            # as noise. Unverified targets stay in unverified_seen for the run
            # summary only, never as an issue row.
            unverified_seen.add((p.id, nl))
            continue
        if st in (404, 410):
            dead_pairs.add((pk, nl))
            emit("arabic_link_dead", "high", p, nl, link, st, "")
            continue
        expected = _hreflang_ar(p) or ref
        if expected and _norm_path(link) != _norm_path(expected):
            emit("arabic_slug_mismatch", "high", p, nl, link, st, expected)

    # Check B: internal 404 with source page (skips pairs already flagged dead
    # by check A — that verdict is stricter and carries the EN context)
    for p, link, nl in pairs:
        pk = nkey(p.url)
        if (pk, nl) in dead_pairs or ("B", pk, nl) in seen_pairs:
            continue
        seen_pairs.add(("B", pk, nl))
        st, _ref, unv = resolve(nl)
        if unv:
            # A link the probe could not judge is NOT a problem (parent,
            # 2026-12-08): 50 rows of "unverified" bury the real 404s and read
            # as noise. Unverified targets stay in unverified_seen for the run
            # summary only, never as an issue row.
            unverified_seen.add((p.id, nl))
            continue
        if st in (404, 410):
            if per_target.get(nl, 0) >= MAX_ISSUES_PER_TARGET:
                continue
            per_target[nl] = per_target.get(nl, 0) + 1
            emit("internal_broken_link", "high", p, nl, link, st, "")

    if skipped:
        for i in out:
            i["details"].setdefault("probe_skipped", skipped)
    return out


register(Check("internal_broken_link", "high", "رابط داخلي 404", "Internal 404 link",
               "رابط داخلي في الصفحة يشير إلى صفحة غير موجودة (404/410). الروابط المكسورة تهدر زحف جوجل وتضر تجربة الزائر.",
               "An internal link on the page points to a missing page (404/410). Broken links waste crawl budget and hurt visitors.",
               "أصلح الرابط ليشير إلى صفحة تعمل أو أعد توجيه الهدف (301) لأقرب بديل.",
               "Fix the link to a working page or 301-redirect the target to the closest alternative.", run))
register(Check("arabic_link_dead", "high", "رابط عربي ميت في صفحة إنجليزية", "Dead Arabic link on English page",
               "صفحة إنجليزية تحت /en/ تربط إلى رابط عربي غير موجود (404/410) — غالبًا سلَج عربي مقطوع من مبدّل اللغة.",
               "An English page under /en/ links to an Arabic URL that does not exist (404/410) — usually a truncated Arabic slug from the language switcher.",
               "صحّح الرابط ليطابق الـpermalink العربي الفعلي للصفحة المقابلة.",
               "Fix the link to match the actual Arabic permalink of the counterpart page.", run))
register(Check("arabic_slug_mismatch", "high", "سلَج عربي غير مطابق في صفحة إنجليزية", "Mismatched Arabic slug on English page",
               "رابط عربي في صفحة /en/ يعمل لكنه لا يطابق الـpermalink المرجعي (الـcanonical للصفحة العربية أو hreflang=ar): سلَج مقطوع أو ناقص أو مختلف.",
               "An Arabic link on an /en/ page works but does not match the reference permalink (the Arabic page's canonical or hreflang=ar): a cut, missing, or different slug.",
               "حدّث الرابط ليساوي الـpermalink المتوقع تمامًا بعد تطبيع الترميز.",
               "Update the link to exactly equal the expected permalink after encoding normalization.", run))
register(Check("link_unverified", "low", "رابط لم يتم التحقق منه", "Link not verified",
               "تعذر التحقق من هدف الرابط في هذا الزحف (429/5xx/خطأ اتصال أو تجاوز حد الفحص) — سيُعاد فحصه في الزحف القادم ولا يُحسب 404.",
               "The link target could not be verified in this crawl (429/5xx/transport error or probe cap) — it will be re-checked next crawl and is NOT counted as 404.",
               "لا إجراء؛ إن تكرر عبر زحفين راجع استجابة السيرفر للزاحف.",
               "No action; if it persists across two crawls, review the server response to the crawler.", run))
