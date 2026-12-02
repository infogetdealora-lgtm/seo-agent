"""Core data model. Full set from the spec; Phase 1 actively uses
projects, crawl_runs, pages, issues, links, redirects. Later-phase tables
are created now so migrations stay additive."""
import datetime as dt
from sqlalchemy import (Column, Integer, String, Text, DateTime, ForeignKey,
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
    created_at = Column(DateTime, default=utcnow)


class Connection(Base):
    __tablename__ = "connections"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    type = Column(String(50))  # wordpress, gsc, ga4, salla, zid
    encrypted_credentials = Column(Text)  # Fernet-encrypted JSON, never logged
    scopes = Column(String(500), default="")
    status = Column(String(20), default="pending")


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    started_at = Column(DateTime, default=utcnow)
    # Watchdog heartbeat: touched at every crawl batch / audit phase / probe
    # target; fail_stalled_runs kills runs whose heartbeat goes quiet.
    last_activity_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)
    status = Column(String(20), default="running")  # running|done|failed
    pages_count = Column(Integer, default=0)
    error = Column(Text)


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
    error = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime)


class BotVisit(Base):
    __tablename__ = "bot_visits"

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    bot = Column(String(60), nullable=False)
    url = Column(String(500), default="")
    ua = Column(String(300), default="")
    ts = Column(DateTime, default=utcnow, index=True)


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
