"""Arabic-first audit report (RTL HTML; PDF via Playwright print when available)."""
import datetime as dt
from zoneinfo import ZoneInfo
from pathlib import Path
from markupsafe import Markup
from jinja2 import Environment, FileSystemLoader, select_autoescape
from app.core.audit.base import REGISTRY
from app.core.audit import checks  # noqa: F401
from app.core.audit.platform_fixes import platform_fix, platform_label
from app.config import get_settings

SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]
SEVERITY_AR = {"critical": "حرجة", "high": "عالية", "medium": "متوسطة",
               "low": "منخفضة", "info": "معلومة"}
SEVERITY_EN = {"critical": "Critical", "high": "High", "medium": "Medium",
               "low": "Low", "info": "Info"}

_env = Environment(loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
                   autoescape=select_autoescape(["html"]))


WEIGHTS = {"critical": 10, "high": 5, "medium": 2, "low": 1, "info": 0}
# Weighted issues per crawled page at which the score is exactly 50/100.
# Six points per page (three medium issues on every page) is a genuinely
# unhealthy site, so the midpoint sits there.
SCORE_HALF_POINT = 6.0


def health_score(issues_by_sev: dict[str, int], pages: int | None = None) -> int:
    """Every issue counts, on a curve that cannot saturate.

    weight per issue: critical 10, high 5, medium 2, low 1, info 0
    w  = total weight / crawled pages      (fair across site sizes)
    score = 100 * K / (K + w),  K = SCORE_HALF_POINT, rounded, bounded 0-100

    Hyperbolic rather than linear so no single severity can flat-line the
    score: it falls fast at first, then approaches 0 without ever jumping
    there, and adding any issue always lowers it (no per-severity caps, which
    used to let the number rise while the issue total rose).
    """
    total = sum(n * WEIGHTS.get(sev, 0) for sev, n in issues_by_sev.items())
    if total <= 0:
        return 100
    n_pages = pages if pages and pages > 0 else 1
    w = total / n_pages
    return max(0, min(100, round(100 * SCORE_HALF_POINT / (SCORE_HALF_POINT + w))))



def _embedded_fonts_css() -> str:
    """Inline IBM Plex Sans Arabic woff2 as base64 so Playwright PDF export
    (set_content, no base URL) renders the brand font too."""
    import base64
    fonts_dir = Path(__file__).resolve().parents[2] / "web" / "static" / "fonts"
    rules = []
    for wt in (400, 700):
        for subset, rng in (("latin", "U+0000-00FF,U+2000-206F"),
                            ("arabic", "U+0600-06FF,U+0750-077F,U+08A0-08FF,U+FB50-FDFF,U+FE70-FEFC")):
            f = fonts_dir / f"plex-arabic-{wt}-{subset}.woff2"
            if f.exists():
                b64 = base64.b64encode(f.read_bytes()).decode()
                rules.append(
                    "@font-face{font-family:'IBM Plex Sans Arabic';font-style:normal;"
                    f"font-weight:{wt};font-display:swap;"
                    f"src:url(data:font/woff2;base64,{b64}) format('woff2');"
                    f"unicode-range:{rng}}}")
    rules.append(":root{--font-body:'IBM Plex Sans Arabic',system-ui,sans-serif}")
    return "".join(rules)

def build_report(project, run, issues, diff, lang: str = "ar",
                 max_pages: int | None = None, locked: bool = False,
                 platform: str = "") -> str:
    """locked=True (free plan): every issue is listed but the fix steps are
    replaced by an upgrade note. platform feeds per-platform fix steps."""
    by_sev = {s: 0 for s in SEVERITY_ORDER}
    grouped: dict[str, list] = {}
    for issue, page in issues:
        by_sev[issue.severity] = by_sev.get(issue.severity, 0) + 1
        grouped.setdefault((issue.check_id, issue.severity), []).append((issue, page))
    sections = []
    for (check_id, sev), rows in sorted(grouped.items(),
                                        key=lambda kv: SEVERITY_ORDER.index(kv[0][1])
                                        if kv[0][1] in SEVERITY_ORDER else 99):
        check = REGISTRY.get(check_id)
        if check:
            title = check.title_ar if lang == "ar" else check.title_en
            if check_id == "near_duplicate":
                # Two-tier ruling: action (>=0.90) vs review (0.80-0.90).
                band = ((rows[0][0].details or {}).get("band"))
                if band == "action":
                    title += " — إجراء" if lang == "ar" else " — action"
                elif band == "review":
                    title += " — مراجعة" if lang == "ar" else " — review"
            explain = check.explain_ar if lang == "ar" else check.explain_en
            fix = check.fix_ar if lang == "ar" else check.fix_en
            severity = sev
        else:
            title, explain, fix = check_id, "", ""
            severity = sev
        pfix = platform_fix(check_id, platform, lang) if platform else ""
        sections.append({"check_id": check_id, "title": title, "explain": explain,
                         "fix": fix, "platform_fix": pfix,
                         "severity": severity, "rows": rows})
    run_started = getattr(run, "started_at", None)
    pages_count = getattr(run, "pages_count", 0) or 0
    sev_labels = SEVERITY_AR if lang == "ar" else SEVERITY_EN
    tpl = _env.get_template("report.html")
    return tpl.render(
        fonts_css=Markup(_embedded_fonts_css()),
        locked=locked,
        platform_label=(platform_label(platform, lang) if platform else ""),
        lang=lang, rtl=(lang == "ar"), project=project, run=run,
        score=health_score(by_sev, pages_count), by_sev=by_sev, sections=sections,
        sev_labels=sev_labels, diff=diff,
        crawl_at=((run_started.replace(tzinfo=dt.timezone.utc) if run_started and run_started.tzinfo is None else run_started)
                  .astimezone(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d %H:%M")
                  + (" (بتوقيت القاهرة)" if lang == "ar" else " (Cairo time)")) if run_started else "",
        generated_at=(dt.datetime.now(dt.timezone.utc)
                      .astimezone(ZoneInfo("Africa/Cairo"))
                      .strftime("%Y-%m-%d %H:%M") + (" (بتوقيت القاهرة)" if lang == "ar" else " (Cairo time)")),
        pages_count=pages_count,
        visual_viewports=(getattr(run, "visual_viewports", "") or ""),
        max_pages=(max_pages if max_pages is not None
                   else get_settings().max_crawl_pages))


def build_client_report(project, run, issues, diff, lang: str = "ar",
                       by: str = "", top_n: int = 5, has_prev: bool = False) -> str:
    """Client-ready summary: score, severity counts, progress, and the top
    priorities in plain language. Only real scan data; no per-URL tables."""
    by_sev = {s: 0 for s in SEVERITY_ORDER}
    groups: dict[tuple, int] = {}
    for issue, _page in issues:
        by_sev[issue.severity] = by_sev.get(issue.severity, 0) + 1
        groups[(issue.check_id, issue.severity)] = groups.get((issue.check_id, issue.severity), 0) + 1
    ranked = sorted(groups.items(), key=lambda kv: (
        SEVERITY_ORDER.index(kv[0][1]) if kv[0][1] in SEVERITY_ORDER else 99, -kv[1]))
    top = []
    for (cid, sev), n in ranked:
        if sev == "info" or len(top) >= top_n:
            continue
        c = REGISTRY.get(cid)
        ar = lang == "ar"
        top.append({"title": (c.title_ar if ar else c.title_en) if c else cid,
                    "explain": ((c.explain_ar if ar else c.explain_en) if c else ""),
                    "fix": ((c.fix_ar if ar else c.fix_en) if c else ""),
                    "severity": sev, "count": n})
    shown = len(top)
    more = max(0, len([1 for (cid, sev), _ in ranked if sev != "info"]) - shown)
    started = getattr(run, "started_at", None)
    cairo = ZoneInfo("Africa/Cairo")
    tz_label = " (بتوقيت القاهرة)" if lang == "ar" else " (Cairo time)"
    crawl_at = ""
    if started:
        st = started.replace(tzinfo=dt.timezone.utc) if started.tzinfo is None else started
        crawl_at = st.astimezone(cairo).strftime("%Y-%m-%d %H:%M") + tz_label
    return _env.get_template("client_report.html").render(
        fonts_css=Markup(_embedded_fonts_css()), lang=lang, rtl=(lang == "ar"),
        project=project, by=("" if (by or "").strip().lower() in ("null","none","undefined","nan") else (by or "").strip()[:80]), score=health_score(by_sev, getattr(run, "pages_count", 0) or 0),
        by_sev=by_sev, sev_order=SEVERITY_ORDER,
        sev_labels=SEVERITY_AR if lang == "ar" else SEVERITY_EN,
        total_issues=sum(by_sev.values()), pages_count=getattr(run, "pages_count", 0) or 0,
        diff=diff, has_prev=has_prev, top=top, more=more, crawl_at=crawl_at,
        generated_at=dt.datetime.now(dt.timezone.utc).astimezone(cairo).strftime("%Y-%m-%d %H:%M") + tz_label)


def html_to_pdf(html: str, out_path: str) -> bool:
    """PDF via Playwright print-to-PDF (correct Arabic shaping/bidi).
    Returns False when Playwright is unavailable."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            page.pdf(path=out_path, format="A4", print_background=True,
                     margin={"top": "15mm", "bottom": "15mm",
                             "left": "12mm", "right": "12mm"})
            browser.close()
        return True
    except Exception:
        return False
