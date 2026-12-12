"""Core data model. Full set from the spec; Phase 1 actively uses
projects, crawl_runs, pages, issues, links, redirects. Later-phase tables
are created now so migrations stay additive."""
import datetime as dt
from sqlalchemy import (Column, Integer, String, Text, DateTime, Date, ForeignKey,
                        Float, Boolean, JSON, UniqueConstraint)
from app.db.session import Base


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(320), unique=True, nullable=False)
    password_hash = Column(String(200), nullable=False)
    is_admin = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    plan = Column(String(20), default="free")  # free|pro|business
    plan_status = Column(String(20), default="active")  # active|trialing|canceled (no billing yet)
    created_at = Column(DateTime, default=utcnow)
    last_login_at = Column(DateTime)
    email_confirmed = Column(Boolean, default=False)
    # Account-level lock: the account can sign in and read everything it
    # already has, but every action that writes or spends is refused.
    features_locked = Column(Boolean, default=False)
    confirm_token = Column(String(80))
    reset_token = Column(String(80))
    reset_expires = Column(DateTime)
    # Per-subscriber service overrides on top of their plan: {feature: value}.
    feature_overrides = Column(JSON, default=dict)


class EmailCode(Base):
    """One-time 6-digit email verification codes (passwordless signup/login).
    Codes are stored HMAC-hashed, expire quickly, and allow few attempts."""
    __tablename__ = "email_codes"
    id = Column(Integer, primary_key=True)
    email = Column(String(320), nullable=False, index=True)
    code_hash = Column(String(128), nullable=False)
    purpose = Column(String(20), default="signup")  # signup|login
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)


class Plan(Base):
    """Subscription plan, managed from the admin dashboard. Structure only:
    price/period describe the offer; no billing is wired yet."""
    __tablename__ = "plans"
    id = Column(Integer, primary_key=True)
    key = Column(String(20), unique=True, nullable=False)  # free|pro|business|...
    name_ar = Column(String(100), nullable=False)
    name_en = Column(String(100), nullable=False)
    price_cents = Column(Integer, default=0)
    currency = Column(String(10), default="EGP")
    period = Column(String(20), default="monthly")  # monthly|yearly|one_time
    order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    features = Column(JSON, default=dict)  # see app.core.plans.FEATURE_DEFS


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    base_url = Column(String(500), nullable=False)
    platform = Column(String(50), default="auto")  # wordpress|woocommerce|salla|zid|shopify|generic
    default_language = Column(String(10), default="ar")
    country = Column(String(10), default="EG")
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    autonomy_level = Column(String(4), default="L1")  # L0-L3, per addendum A
    bot_token = Column(String(40))  # public beacon capability token
    # AI-bot choices the owner saved on /projects/{id}/robots (Kareem UX round,
    # 2026-12-03: the page used to forget them on reload).
    blocked_bots = Column(JSON, default=list)
    created_at = Column(DateTime, default=utcnow)


class Connection(Base):
    __tablename__ = "connections"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    type = Column(String(50))  # wordpress, gsc, ga4, salla, zid
    encrypted_credentials = Column(Text)  # Fernet-encrypted JSON, never logged
    scopes = Column(String(500), default="")
    status = Column(String(20), default="pending")
    # Outcome of the last sync attempt, shown in the UI so a silent failure is
    # never silent again (Kareem UX round: GSC sync wrote 0 rows with no trace).
    sync_attempted_at = Column(DateTime)
    sync_rows = Column(Integer, default=0)
    # The window that last sync actually pulled. The row count alone reads like
    # a total and a shorter window looks like lost data (measured 2026-12-12:
    # 925 on the first 28-day sync, 631 on a four-day overlap sync).
    sync_window_start = Column(Date)
    sync_window_end = Column(Date)
    sync_error = Column(Text)


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    started_at = Column(DateTime, default=utcnow)
    # Watchdog heartbeat: touched at every crawl batch / audit phase / probe
    # target; fail_stalled_runs kills runs whose heartbeat goes quiet.
    last_activity_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)
    # queued|claimed|running|done|failed. 'queued' and 'claimed' belong to the
    # worker queue (app/core/crawler/queue.py): the row is written by the API
    # and claimed by a separate process, so the status is what tells the two
    # apart. The thread runner never uses the first two.
    status = Column(String(20), default="running")
    # The page cap the API decided at click time, kept on the row so the
    # worker runs the same allowance the user's plan gave him.
    queue_cap = Column(Integer, default=0)
    queued_at = Column(DateTime)
    # Lease: who holds the row and until when. A row whose lease ran out is
    # given back to the queue by the reaper, so a dead worker cannot pin a
    # scan "running" forever.
    claimed_by = Column(String(80))
    claimed_at = Column(DateTime)
    lease_expires_at = Column(DateTime, index=True)
    attempts = Column(Integer, default=0)
    pages_count = Column(Integer, default=0)
    error = Column(Text)
    # How many times startup auto-resume relaunched this run (deploy safety:
    # a crawl that crashes the dyno must not become a boot loop).
    resume_count = Column(Integer, default=0)
    # Discovered but not yet crawled: the resume starts here instead of at the
    # home page, so a stopped scan continues where it stopped (2026-12-05).
    frontier = Column(JSON, default=list)
    # checks the audit could not run (its own timeout or the run's budget):
    # shown on the project page, not buried in the error log (2026-12-05)
    audit_skipped = Column(Integer, default=0)
    # the first check the audit could not run: the next scan starts there
    # instead of re-running the 37 that already passed (2026-12-05)
    audit_resume_from = Column(String(60))
    # The live checklist as it stood at the last checkpoint (JSON). The store
    # itself is in memory; this is what a restart restores, so the screen never
    # falls back to «68 مستنيين» over a run that already measured 35 checks
    # (Fathi, item 78, 2026-12-06).
    live_checks = Column(Text)
    # The viewports the browser phase actually rendered, e.g. "390x844" when the
    # container only had room for one. The report says so instead of letting a
    # one-viewport measurement read as full visual coverage (item 88).
    visual_viewports = Column(String(60))
    # The robots.txt the crawl actually read (R85). Disallowing CSS or JS stops
    # Google seeing the page as a user does, and only the file says whether the
    # site does it. Kept on the run so the audit can check it without a fetch.
    robots_text = Column(Text)
    # How many <image:loc> entries the sitemaps the crawl read carried (R10).
    # 0 with images on the pages is the finding: the images are declared
    # nowhere a crawler looks.
    sitemap_images = Column(Integer, default=0)


class Page(Base):
    __tablename__ = "pages"
    id = Column(Integer, primary_key=True)
    crawl_run_id = Column(Integer, ForeignKey("crawl_runs.id"), nullable=False)
    url = Column(String(1000), nullable=False)
    final_url = Column(String(1000))
    status_code = Column(Integer)
    title = Column(Text)
    meta_description = Column(Text)
    h1 = Column(Text)
    h1_count = Column(Integer, default=0)
    canonical = Column(String(1000))
    robots_meta = Column(String(200))
    word_count = Column(Integer, default=0)
    lang = Column(String(20))
    load_ms = Column(Integer)
    schema_json = Column(JSON)
    internal_links = Column(JSON)   # list of absolute URLs found on the page
    images_without_alt = Column(Integer, default=0)
    content_hash = Column(String(64))
    shingles = Column(JSON)         # for near-duplicate detection
    from_sitemap = Column(Boolean, default=False)
    redirect_chain = Column(JSON)   # list of (url, status) hops
    js_rendered = Column(Boolean, default=False)
    extras = Column(JSON)           # citability signals: first paragraph, headings, stats...


class FreeScan(Base):
    """Public no-signup scan from the landing page. Self-contained: pages
    and issues are stored as JSON, rate-limited per IP."""
    __tablename__ = "free_scans"
    id = Column(Integer, primary_key=True)
    token = Column(String(40), unique=True, nullable=False)
    url = Column(String(500), nullable=False)
    ip = Column(String(64), default="")
    status = Column(String(20), default="running")  # running|done|failed
    platform = Column(String(50), default="")
    score = Column(Integer)
    pages_count = Column(Integer, default=0)
    issues = Column(JSON)
    pages = Column(JSON)
    error = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)


class Issue(Base):
    __tablename__ = "issues"
    id = Column(Integer, primary_key=True)
    crawl_run_id = Column(Integer, ForeignKey("crawl_runs.id"), nullable=False)
    page_id = Column(Integer, ForeignKey("pages.id"), nullable=True)
    check_id = Column(String(60), nullable=False)
    severity = Column(String(10), nullable=False)  # critical|high|medium|low|info
    details = Column(JSON)


class GscFixLog(Base):
    """Item 11: one row per Search Console fix attempt, with what changed.

    The panel has to be able to say what a fix did, so the old and the new
    value are stored, not just the outcome.
    """
    __tablename__ = "gsc_fix_log"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    check = Column(String(40))          # sitemap, permission, ...
    action = Column(String(200))        # what was attempted
    before = Column(Text)
    after = Column(Text)
    status = Column(String(20))         # applied | failed | skipped
    created_at = Column(DateTime, default=utcnow)


class GscQuery(Base):
    __tablename__ = "gsc_queries"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    date = Column(DateTime)
    query = Column(String(500))
    page = Column(String(1000))
    clicks = Column(Integer, default=0)
    impressions = Column(Integer, default=0)
    ctr = Column(Float, default=0)
    position = Column(Float, default=0)


class BingQuery(Base):
    """Bing Webmaster weekly query stats (one row per week x query), per project."""
    __tablename__ = "bing_queries"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    week = Column(DateTime)
    query = Column(String(500))
    clicks = Column(Integer, default=0)
    impressions = Column(Integer, default=0)
    position = Column(Float, default=0)


class KeywordVolume(Base):
    """Bing Keyword Research: weekly market impressions per term, per project.

    source is a column, not a constant, so a number can never be rendered
    without saying where it came from (parent rule, 2026-12-06).
    """
    __tablename__ = "keyword_volume"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    term = Column(String(500), nullable=False)
    country = Column(String(8), default="")
    language = Column(String(20), default="")
    week = Column(DateTime)
    impressions = Column(Integer, default=0)
    broad = Column(Integer, default=0)
    source = Column(String(40), default="Bing")
    fetched_at = Column(DateTime)


class KeywordSignal(Base):
    """A demand signal per term that is not a search volume.

    Google Autocomplete says whether Google completes a phrase, which is not a
    volume, so it lives in its own table with its own source: it can sit next
    to a number, never in place of it (parent decision, 2026-12-08).
    """
    __tablename__ = "keyword_signal"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    term = Column(String(500), nullable=False)
    source = Column(String(40), default="Google Suggest")
    value = Column(Integer, default=0)
    fetched_at = Column(DateTime)


class ProjectKeyword(Base):
    """A keyword the project chose to track, with the source it came from.

    The idea list recombines our own Search Console queries, so an idea has no
    impressions of its own until something measures it. This row is that
    decision: the term and where it came from, never an invented number. The
    keywords tab lists these next to the real queries and the Bing pull can ask
    about them (item 81).
    """
    __tablename__ = "project_keyword"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    term = Column(String(500), nullable=False)
    source = Column(String(40), default="gsc_idea")
    created_at = Column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("project_id", "term", name="uq_project_keyword"),)


class KeywordTrend(Base):
    """Google Trends interest for a term: an index, never a volume.

    Trends answers 0-100 relative interest with no key and no quota of ours, so
    a keyword can carry a real demand reading even while the Bing key is
    throttled. It sits next to a volume and never in place of one: an index is
    not a count of searches (parent, 2026-12-08).
    """
    __tablename__ = "keyword_trend"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    term = Column(String(500), nullable=False)
    interest = Column(Integer, default=0)
    source = Column(String(40), default="Google Trends")
    fetched_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("project_id", "term", name="uq_keyword_trend"),)


class ImageCompress(Base):
    """One compressed image per row: the monthly counter for the free tool.

    The cap is the plan feature `img_compress`, never a number in the route,
    and nothing about the file itself is stored (parent, 2026-12-08).
    """
    __tablename__ = "image_compress"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    month = Column(String(7), nullable=False, index=True)   # YYYY-MM
    in_bytes = Column(Integer, default=0)
    out_bytes = Column(Integer, default=0)
    created_at = Column(DateTime)


class Opportunity(Base):
    __tablename__ = "opportunities"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    type = Column(String(50))
    target = Column(String(1000))
    score = Column(Float, default=0)
    evidence = Column(JSON)
    status = Column(String(20), default="open")


class Task(Base):
    __tablename__ = "tasks"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    week = Column(String(10))
    title_ar = Column(Text)
    title_en = Column(Text)
    impact = Column(Integer, default=0)
    effort = Column(Integer, default=0)
    status = Column(String(20), default="open")
    linked_changes = Column(JSON)


class Change(Base):
    __tablename__ = "changes"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    entity_type = Column(String(50))
    entity_id = Column(String(100))
    field = Column(String(100))
    before = Column(Text)
    after = Column(Text)
    reason_ar = Column(Text)
    status = Column(String(20), default="proposed")  # proposed|approved|applied|verified|rolled_back|rejected
    approved_by = Column(String(200))
    applied_at = Column(DateTime)
    verified_at = Column(DateTime)
    created_at = Column(DateTime, default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    type = Column(String(50))
    payload = Column(JSON)
    created_at = Column(DateTime, default=utcnow)
    seen = Column(Boolean, default=False)


class LlmUsage(Base):
    __tablename__ = "llm_usage"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    task = Column(String(100))
    tokens_in = Column(Integer, default=0)
    tokens_out = Column(Integer, default=0)
    cost_estimate = Column(Float, default=0)
    created_at = Column(DateTime, default=utcnow)


class GenAiDaily(Base):
    """One day from a Search Console generative-AI export (manual import).

    The report is UI-only (no API), so the user uploads the export. Kept tiny:
    one row per day with activity, no indexes, replaced per date on re-import."""
    __tablename__ = "genai_daily"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    date = Column(DateTime)
    clicks = Column(Integer, default=0)
    impressions = Column(Integer, default=0)
    ctr = Column(Float, default=0)
    imported_at = Column(DateTime, default=utcnow)


class AiVisibility(Base):
    """One AI-visibility probe answer (research plan phase 5).

    Deliberately tiny: no indexes and a hard cap per project (see the route),
    because the free Neon plan pays for every row read and written."""
    __tablename__ = "ai_visibility"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    question = Column(String(300))
    mentioned = Column(Boolean, default=False)
    cited = Column(Boolean, default=False)
    position = Column(Integer, default=0)
    excerpt = Column(String(400), default="")
    answer = Column(Text, default="")          # the model's words, shown on the page
    model = Column(String(60), default="")     # which model actually answered
    run_tag = Column(String(20), default="")   # groups one run's rows together
    secs = Column(Float, default=0)            # how long that answer took
    provider = Column(String(20), default="")
    created_at = Column(DateTime, default=utcnow)


class PageSpeedResult(Base):
    """One Google PageSpeed Insights measurement for a project's homepage.
    Written status=running, flipped to done/failed by the background job."""
    __tablename__ = "pagespeed_results"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    url = Column(String(1000), nullable=False)
    strategy = Column(String(10), default="mobile")  # mobile|desktop
    status = Column(String(20), default="running")  # running|done|failed
    scores = Column(JSON)       # {performance, accessibility, best_practices, seo}
    metrics = Column(JSON)      # {fcp: {display, value}, lcp: ..., tbt, cls, si, tti}
    field_data = Column(JSON)   # CrUX real-user data when available
    audits = Column(JSON)       # the failing audits, biggest first
    claimed_by = Column(String(80), default="")
    claimed_at = Column(DateTime)
    error = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)


class AppSetting(Base):
    """One app-wide setting, written from the admin screen.

    The PageSpeed key used to live in the environment only, which meant a
    redeploy to change it and no way for the owner to set it (parent,
    2026-12-11). Values that are secrets are stored encrypted.
    """
    __tablename__ = "app_settings"
    key = Column(String(60), primary_key=True)
    value = Column(Text, default="")
    updated_at = Column(DateTime, default=utcnow)


class BotVisit(Base):
    __tablename__ = "bot_visits"

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    bot = Column(String(60), nullable=False)
    url = Column(String(500), default="")
    ua = Column(String(300), default="")
    ts = Column(DateTime, default=utcnow, index=True)


class BingAiDaily(Base):
    """One row from a Bing Webmaster Tools "AI Performance" export.

    Microsoft publishes no API for citations or grounding queries: the report
    lives in the Bing UI and the only way out is its own CSV/Excel download.
    So one row here is one line of that export, kept with its date and its
    grounding query. Re-importing a date replaces that date, never duplicates
    it."""
    __tablename__ = "bing_ai_daily"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    date = Column(DateTime, index=True)
    query = Column(String(300), default="")
    citations = Column(Integer, default=0)
    cited_pages = Column(Integer, default=0)
    imported_at = Column(DateTime, default=utcnow)


# --- Column-length safety (Kareem 2026-12-02) -------------------------------
# Real-world values (OAuth redirect URLs, odd lang/robots/header values)
# overflow VARCHAR(n) on Postgres; one bad row aborts the whole flush and
# poisons the session. Clip every String column to its declared length
# before INSERT/UPDATE, app-wide. (SQLite does not enforce lengths, so tests
# assert on the clipped attribute.)
from sqlalchemy import event as _event


def _clip_string_columns(mapper, connection, target):
    for col in target.__table__.columns:
        n = getattr(col.type, "length", None)
        if n and isinstance(col.type, String):
            val = getattr(target, col.key, None)
            if isinstance(val, str) and len(val) > n:
                setattr(target, col.key, val[:n])


_event.listen(Base, "before_insert", _clip_string_columns, propagate=True)
_event.listen(Base, "before_update", _clip_string_columns, propagate=True)


class ClientProfile(Base):
    """Phase 2 client intake: who the client is and who they compete with.
    One row per project; created by create_all (no ALTER)."""
    __tablename__ = "client_profiles"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, unique=True)
    markets = Column(JSON, default=list)       # ISO country codes
    industry = Column(String(100))
    competitors = Column(JSON, default=list)   # bare domains, max 10
    channels = Column(JSON, default=list)      # keys from client_profile.CHANNELS
    goals = Column(Text)
    updated_at = Column(DateTime, default=utcnow)


class ClientEvent(Base):
    """Timeline entries written by the app (profile saved, ...). Crawls and
    connections are read live from their own tables, never duplicated here."""
    __tablename__ = "client_events"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    kind = Column(String(40), nullable=False)
    detail = Column(String(300))
    created_at = Column(DateTime, default=utcnow)


class UserAiKey(Base):
    """Per-user BYOK key for the AI chat. Encrypted at rest (Fernet), write-only:
    only last4 is ever shown back. One row per (user, provider)."""
    __tablename__ = "user_ai_keys"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_user_ai_provider"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    provider = Column(String(20), nullable=False)  # openai|anthropic|gemini
    encrypted_key = Column(Text, nullable=False)
    last4 = Column(String(8), default="")
    model = Column(String(80), default="")
    created_at = Column(DateTime, default=utcnow)
    last_ok_at = Column(DateTime)


class CodePage(Base):
    """A page on the client's own coupon site that publishes codes (one row per
    store page per language). Codes live inside store pages, not on their own
    URLs, so the page is the unit that can 404 or go soft-404."""
    __tablename__ = "code_pages"
    __table_args__ = (UniqueConstraint("project_id", "url", name="uq_code_page_url"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    store_name = Column(String(200), default="")
    lang = Column(String(5), default="ar")  # ar|en
    url = Column(String(700), nullable=False)
    http_status = Column(Integer)
    canonical = Column(String(700), default="")
    page_updated_at = Column(DateTime)   # the page's own "last updated" date
    status = Column(String(20), default="ok")  # ok|missing|soft404|error
    first_seen_at = Column(DateTime, default=utcnow)
    last_checked_at = Column(DateTime)


class CouponCode(Base):
    """One published code per store (both language pages fold into this row).
    evidence_tier never means "the code works" - see app/core/codes/evidence.py."""
    __tablename__ = "coupon_codes"
    __table_args__ = (UniqueConstraint("project_id", "store_key", "code_norm",
                                       name="uq_coupon_code"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    store_name = Column(String(200), default="")
    store_key = Column(String(200), default="")   # normalised store name
    code = Column(String(60), nullable=False)     # as published
    code_norm = Column(String(60), nullable=False)  # upper, stripped: the key
    kind = Column(String(10), default="code")     # code|deal
    terms_text = Column(Text, default="")
    terms_state = Column(String(10), default="none")  # none|generic|specific
    evidence_tier = Column(String(12), default="unverified")  # tested|updated|unverified
    evidence_date = Column(DateTime)
    expected_host = Column(String(200), default="")  # store host learned from /go/
    state = Column(String(12), default="active")     # active|missing
    first_seen_at = Column(DateTime, default=utcnow)
    last_seen_at = Column(DateTime)
    last_checked_at = Column(DateTime)


class CodeCheckRun(Base):
    __tablename__ = "code_check_runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    started_at = Column(DateTime, default=utcnow)
    last_activity_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)
    status = Column(String(20), default="running")  # running|done|failed
    pages_checked = Column(Integer, default=0)
    codes_checked = Column(Integer, default=0)
    alerts_created = Column(Integer, default=0)
    error = Column(Text)


class CodeCheck(Base):
    """One row per (run, code, language page): the four checks plus the
    evidence tier read off the page."""
    __tablename__ = "code_checks"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("code_check_runs.id"), nullable=False)
    code_id = Column(Integer, ForeignKey("coupon_codes.id"), nullable=False)
    page_id = Column(Integer, ForeignKey("code_pages.id"), nullable=True)
    lang = Column(String(5), default="ar")
    page_ok = Column(Boolean, default=False)
    code_is_text = Column(Boolean, default=False)
    terms_state = Column(String(10), default="none")
    evidence_tier = Column(String(12), default="unverified")
    evidence_date = Column(DateTime)
    evidence_age_days = Column(Integer)
    link_ok = Column(Boolean, default=False)
    link_status = Column(Integer)
    link_host = Column(String(200), default="")
    link_verdict = Column(String(20), default="")
    go_url = Column(String(700), default="")
    verdict = Column(String(20), default="ok")
    detail = Column(JSON)
    checked_at = Column(DateTime, default=utcnow)


class ProjectSetting(Base):
    """Per-project switches (advanced fields, ...). New table, never an ALTER."""
    __tablename__ = "project_settings"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    key = Column(String(60), nullable=False)
    value = Column(Text)

class UserFlag(Base):
    """Per-user, server-side UI state (created by create_all, no ALTER).

    The onboarding tour used to be remembered in localStorage, so it came back
    on every new browser or device. One row per (user, key) makes "seen" follow
    the account."""
    __tablename__ = "user_flags"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    key = Column(String(50), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_user_flag"),)


class Subscription(Base):
    """One subscription period for one account.

    The newest row in an active state is the account's current subscription;
    older rows stay as history. The plan itself still lives on users.plan, so
    every existing limit check keeps working unchanged. No billing is wired:
    the admin records the period after the transfer arrives."""
    __tablename__ = "subscriptions"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    plan_key = Column(String(20), nullable=False, default="free")
    status = Column(String(20), default="active")  # active|trialing|canceled|expired
    started_at = Column(DateTime, default=utcnow)
    ends_at = Column(DateTime)
    canceled_at = Column(DateTime)
    note = Column(String(300), default="")
    created_by = Column(String(320), default="")   # admin email that opened it
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)

    @property
    def days_left(self):
        """Whole days until the period ends (0 once it has passed)."""
        if not self.ends_at:
            return None
        return max(0, (self.ends_at - utcnow()).days)


class AdminAudit(Base):
    """Who did what, to whom, and when, for every admin action.

    Deliberately not foreign-keyed to users: the trail has to survive the
    account it describes being deleted."""
    __tablename__ = "admin_audit"
    id = Column(Integer, primary_key=True)
    ts = Column(DateTime, default=utcnow, index=True)
    actor_id = Column(Integer)
    actor_email = Column(String(320), default="", index=True)
    action = Column(String(60), nullable=False, index=True)
    target_user_id = Column(Integer, index=True)
    target_email = Column(String(320), default="", index=True)
    detail = Column(JSON, default=dict)
    ip = Column(String(64), default="")


class DebugError(Base):
    """One handled exception, readable from inside the app.

    The hosting dashboard's log view stopped rendering, so a failure could not
    be diagnosed from outside; this table is the in-app copy (parent,
    2026-12-05)."""
    __tablename__ = "debug_errors"
    id = Column(Integer, primary_key=True)
    ts = Column(DateTime, default=utcnow, index=True)
    where = Column(String(120), default="")
    path = Column(String(300), default="")
    method = Column(String(10), default="")
    user_email = Column(String(320), default="")
    exc_type = Column(String(120), default="")
    exc_message = Column(Text, default="")
    stack = Column(Text, default="")
    extra = Column(String(500), default="")

class AeoQuestion(Base):
    """One buyer question in the AEO set (OpenAEO method, MIT).

    The qid is stable across runs on purpose: a rerun compares like for like,
    and a question that changes wording becomes a new row instead of rewriting
    the history of the old one."""
    __tablename__ = "aeo_questions"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, index=True, nullable=False)
    qid = Column(String(60), index=True, nullable=False)
    text = Column(Text, nullable=False)
    kind = Column(String(20), default="best")
    branded = Column(Boolean, default=False)
    locale = Column(String(5), default="ar")
    created_at = Column(DateTime, default=utcnow)


class AeoAnswer(Base):
    """One answer, stored verbatim with the model that produced it."""
    __tablename__ = "aeo_answers"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, index=True, nullable=False)
    run_id = Column(String(40), index=True, default="")
    question_id = Column(Integer, index=True, nullable=False)
    sample = Column(Integer, default=0)
    provider = Column(String(40), default="")
    model = Column(String(80), default="")
    text = Column(Text, default="")
    empty = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow, index=True)


class AeoScore(Base):
    """The three numbers per answer, with the sentence each came from."""
    __tablename__ = "aeo_scores"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, index=True, nullable=False)
    run_id = Column(String(40), index=True, default="")
    answer_id = Column(Integer, index=True, nullable=False)
    mentioned = Column(Boolean, default=False)
    cited = Column(Boolean, default=False)
    recommended = Column(Boolean, default=False)
    position = Column(Integer)
    evidence = Column(Text, default="")
    competitors = Column(JSON, default=list)
    nobody = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow, index=True)


class AeoClaim(Base):
    """What an answer says about us, checked against the live site."""
    __tablename__ = "aeo_claims"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, index=True, nullable=False)
    run_id = Column(String(40), index=True, default="")
    answer_id = Column(Integer, index=True, default=0)
    claim = Column(Text, default="")
    matched = Column(Boolean, default=False)
    source_url = Column(String(600), default="")
    detail = Column(String(400), default="")
    created_at = Column(DateTime, default=utcnow)

class SerpSnapshot(Base):
    """The stored Google result order for one keyword (defect 82).

    One row per (project, keyword, market, language, device): a refresh
    replaces it, so the table can never hold two versions of the same answer.
    `our_position` is None when the domain was not in the results we fetched,
    which is not the same as "not in Google" and must not be rendered as a
    number. `source` is a column so no row can be shown without its source.
    """
    __tablename__ = "serp_snapshots"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    keyword = Column(String(500), nullable=False)
    country = Column(String(8), default="")
    language = Column(String(20), default="")
    device = Column(String(16), default="desktop")
    fetched_at = Column(DateTime, index=True)
    our_domain = Column(String(255), default="")
    our_position = Column(Integer)
    top_domain = Column(String(255), default="")
    top_url = Column(String(800), default="")
    results = Column(JSON, default=list)
    related = Column(JSON, default=list)
    source = Column(String(40), default="SerpApi")


class SerpPull(Base):
    """One row per spent search, so the budget is counted, not estimated.

    A failed call is kept with ok=False: it did not consume the plan, and the
    page can say a search was attempted and failed instead of hiding it.
    """
    __tablename__ = "serp_pulls"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    keyword = Column(String(500), default="")
    ok = Column(Boolean, default=True)
    created_at = Column(DateTime, index=True, default=utcnow)


class RemRun(Base):
    """One competitor teardown collected by REM (reverse-engineer-marketing).

    Slice 1 stores evidence only: no model is called, so `provider`/`model`
    stay empty until the report step lands. `bundle` is the raw JSON the
    collector printed (22-31 KB measured, capped at 2 MB in the collector).
    A failed run keeps its error so the page can say what went wrong instead
    of showing an empty teardown.
    """
    __tablename__ = "rem_runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    domain = Column(String(253), nullable=False)
    status = Column(String(20), default="running")  # running|done|failed
    bundle = Column(JSON)
    scorecard = Column(JSON)
    evidence_count = Column(Integer, default=0)
    unknown_count = Column(Integer, default=0)
    harness = Column(String(40), default="")
    error = Column(Text)
    created_at = Column(DateTime, default=utcnow, index=True)
    finished_at = Column(DateTime)
