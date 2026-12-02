"""Client intake: validation and the live timeline. Pure functions, no I/O
except the timeline query. Nothing here fetches the competitor domains."""
import re
from app.core.countries import COUNTRY_CODES

CHANNELS = ["organic", "paid", "social", "email", "marketplace", "affiliate", "direct"]
INDUSTRIES = ["coupons", "ecommerce", "fashion", "electronics", "food", "travel",
              "services", "education", "health", "realestate", "media", "other"]
MAX_COMPETITORS = 10
MAX_GOALS = 1000
_DOMAIN = re.compile(r"^(?=.{4,100}$)([a-z0-9\u0621-\u064a]([a-z0-9\u0621-\u064a-]{0,61}[a-z0-9\u0621-\u064a])?\.)+[a-z\u0621-\u064a]{2,24}$")


def clean_domain(raw: str) -> str | None:
    """'https://www.Noon.com/ar/x?y' -> 'noon.com'; None when not a domain."""
    s = (raw or "").strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = re.split(r"[/?#]", s, 1)[0]
    if re.search(r"\s", s):  # "a b.com" is not a domain: reject, don't guess
        return None
    s = s.split("@")[-1].split(":")[0].strip(".")
    if s.startswith("www."):
        s = s[4:]
    return s if _DOMAIN.match(s) else None


def parse_competitors(text: str, own_domain: str = "") -> tuple[list[str], list[str]]:
    """-> (clean unique domains, rejected raw entries). Own site is skipped."""
    own = clean_domain(own_domain) or ""
    ok, bad = [], []
    for part in re.split(r"[\n,;]+", text or ""):
        if not part.strip():
            continue
        d = clean_domain(part)
        if d is None:
            bad.append(part.strip()[:60])
        elif d != own and d not in ok:
            ok.append(d)
    if len(ok) > MAX_COMPETITORS:
        bad.extend(ok[MAX_COMPETITORS:])
        ok = ok[:MAX_COMPETITORS]
    return ok, bad


def clean_profile(markets, industry, competitors_text, channels, goals, own_domain=""):
    comp, bad = parse_competitors(competitors_text, own_domain)
    return {
        "markets": [m for m in dict.fromkeys(x.upper() for x in markets) if m in COUNTRY_CODES][:12],
        "industry": industry if industry in INDUSTRIES else None,
        "competitors": comp,
        "channels": [c for c in dict.fromkeys(channels) if c in CHANNELS],
        "goals": (goals or "").strip()[:MAX_GOALS],
    }, bad


def timeline(db, project, limit: int = 30) -> list[dict]:
    """Newest first: created, profile edits, crawls. Live reads."""
    from app.db.models import ClientEvent, CrawlRun
    ev = [{"at": project.created_at, "kind": "created", "detail": ""}]
    for e in db.query(ClientEvent).filter_by(project_id=project.id).order_by(ClientEvent.id.desc()).limit(limit):
        ev.append({"at": e.created_at, "kind": e.kind, "detail": e.detail or ""})
    for r in (db.query(CrawlRun).filter_by(project_id=project.id)
              .filter(CrawlRun.status.in_(("done", "failed")))
              .order_by(CrawlRun.id.desc()).limit(limit)):
        ev.append({"at": r.finished_at or r.started_at,
                   "kind": "crawl_done" if r.status == "done" else "crawl_failed",
                   "detail": str(r.pages_count or 0)})
    ev = [e for e in ev if e["at"]]
    ev.sort(key=lambda e: e["at"], reverse=True)
    return ev[:limit]
