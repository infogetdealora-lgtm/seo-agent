from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    secret_key: str = "dev-secret"
    encryption_key: str = ""
    database_url: str = "sqlite:///./seo_agent.db"
    app_base_url: str = ""  # canonical public base (beacon JS must not trust Host header)
    admin_email: str = "admin@example.com"
    admin_password: str = ""  # empty = the admin sets their own by reset
    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_model: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    pagespeed_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    salla_client_id: str = ""
    salla_client_secret: str = ""
    zid_client_id: str = ""
    zid_client_secret: str = ""
    max_crawl_pages: int = 500
    crawl_rate_limit_rps: float = 2.0  # gentle default; shared hosts (e.g. Hostinger) 429 at 8 rps
    link_probe_max: int = 300  # uncrawled internal link targets probed per run (weekly link checks)
    link_probe_max_manual: int = 20  # manual scans probe at most this many targets (weekly does the full pass)
    link_probe_max_seconds_manual: int = 150
    link_probe_max_seconds: int = 1800
    link_probe_interval: float = 6.0  # seconds between probes; Sherif: 5-10s, honor Retry-After
    # Visual audit: the rendered page in a real browser at the three widths the
    # design is judged at. Off = the audit stays HTML-only. The page cap keeps a
    # weekly run's browser time bounded; manual scans render one page.
    visual_audit: bool = True
    visual_max_pages: int = 3
    visual_max_pages_manual: int = 1
    visual_viewports: str = "1440x900,390x844,320x568"
    visual_timeout_ms: int = 20000
    visual_max_seconds: int = 240
    visual_max_per_check: int = 5
    monthly_token_budget_default: int = 1_000_000
    app_default_lang: str = "ar"
    # Sales WhatsApp for the plan buttons on the landing page (digits with the
    # country code, e.g. 201234567890). Empty = the buttons are not rendered:
    # no number is ever invented in code (Ahmed owns the number).
    sales_whatsapp: str = ""
    # Weekly published-code audit (parent decision, 2026-12-03): couponatkom
    # only for now. Empty string = no project gets it.
    code_audit_project_ids: str = "1"
    code_audit_our_delay_s: float = 0.5   # own site: 2 req/s, weekly, polite
    code_audit_store_delay_s: float = 2.0  # third-party store probes: 1 per 2s
    code_audit_max_store_probes: int = 120


@lru_cache
def get_settings() -> Settings:
    return Settings()
