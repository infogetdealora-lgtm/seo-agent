"""Check registry. Each check lives in its own file and registers itself.
A check receives the crawl context and yields Issue dicts."""
from dataclasses import dataclass, field

REGISTRY: dict[str, "Check"] = {}


@dataclass
class Check:
    check_id: str
    severity: str
    title_ar: str
    title_en: str
    explain_ar: str
    explain_en: str
    fix_ar: str
    fix_en: str
    run: object = field(default=None, compare=False)  # fn(ctx) -> list[dict]

    def issues(self, ctx) -> list[dict]:
        # a shared run() may emit several check ids; keep only this check's
        # run() is memoised per ctx: a run() shared by several check ids (e.g. the
        # link probe pass) must execute once per crawl, not once per registered id
        cache = ctx.__dict__.setdefault("_run_cache", {})
        key = id(self.run)
        if key not in cache:
            cache[key] = list(self.run(ctx))
        return [i for i in cache[key] if i.get("check_id", self.check_id) == self.check_id]


def register(check: Check):
    REGISTRY[check.check_id] = check
    return check


@dataclass
class Ctx:
    pages: list           # Page rows of this crawl run (status 200 mostly)
    all_pages: list       # all Page rows including errors
    base_url: str
    settings: object
    # Latest stored PageSpeed result for the project, already flattened by
    # checks.core_web_vitals.payload_from_row; None when none was ever run.
    pagespeed: dict | None = None
    # The robots.txt this crawl read, empty when there was none (R85).
    robots_text: str = ""
    # <image:loc> entries the sitemaps carried (R10).
    sitemap_images: int = 0
    # True when the crawl stopped at its page cap: the site has pages this run
    # never saw, so a site-wide check must say "cannot tell", never "missing"
    # (project 20, 2026-12-10: /about-us/ answers 200 and was still reported
    # missing, because the cap cut it out of the 40 pages that were crawled).
    partial_crawl: bool = False

    @property
    def ok_pages(self):
        return [p for p in self.all_pages if p.status_code == 200]
