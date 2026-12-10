from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    secret_key: str = "dev-secret"
    # Zuhoor's own measurement tags (T1/T2). Empty = no tag is rendered.
    # Set in the environment: SITE_GA4_ID=G-XXXX, SITE_GTM_ID=GTM-XXXX.
    site_ga4_id: str = ""
    site_gtm_id: str = ""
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
    # Default page cap (Ahmed, 2026-12-05: 'sites have a lot of pages').
    # Env-configurable (MAX_CRAWL_PAGES); a project can override it in
    # project_settings['max_pages']. The plan cap still lowers it, and a
    # plan cap is a pricing decision, not a code one.
    max_crawl_pages: int = 5000
    # Ahmed, 2026-12-05: 492 pages took 10:36 (~1.3s/page). The crawler had
    # 6 threads but a global 2 rps gate throttled them into a single file,
    # and every fetch paid that gate twice. 4 rps + real parallelism; the
    # adaptive 429 penalty below still backs a host off when it pushes back.
    crawl_rate_limit_rps: float = 4.0
    crawl_workers: int = 8  # parallel page workers
    # Wall-clock budget for the page phase (was a hardcoded 480s, which cut
    # every real site at ~480 pages and recorded the run as 'done').
    crawl_time_budget_s: int = 3600
    crawl_render_workers: int = 2  # concurrent JS renders (Playwright is heavy)
    link_probe_max: int = 300  # uncrawled internal link targets probed per run (weekly link checks)
    link_probe_max_manual: int = 20  # manual scans probe at most this many targets (weekly does the full pass)
    # 20 targets at 6s spacing is ~120s on paper, but each target is a real
    # request: measured on run 55 (2026-12-10) the pass took ~260s, so a 150s
    # ceiling killed it every time and the two link checks came back skipped
    # (108/110, __audit_budget__). 300 leaves the pass room to finish.
    link_probe_max_seconds_manual: int = 300
    link_probe_max_seconds: int = 1800
    # One target cannot own the pass: every hop pays the spacing, a 15s request
    # timeout and up to 60s of Retry-After, times MAX_HOPS. Past this ceiling
    # the target is unverified (re-checked next run), never a 404.
    link_probe_per_target_s: int = 30
    # The crawl had a time budget but the audit phase did not: 68 checks plus
    # 20 link probes ran for 5 minutes after a 5s crawl (Fathi, 2026-12-05).
    # Its own ceiling, and hitting it marks the run Incomplete.
    # Render Free is 512MB on one instance: six parallel page fetches plus the
    # audit pushed it over and the proxy answered 502 for the whole app
    # (8:52, 2026-12-05). Two workers, one crawl at a time, and a hard cap on
    # the HTML kept per page.
    crawl_workers: int = 2
    crawl_max_concurrent: int = 1
    crawl_gate_wait_s: int = 30
    crawl_queue_wait_s: int = 1800  # a queued scan waits for the slot, never fails
    crawl_max_html_bytes: int = 2_000_000
    # Who runs a scan: "thread" (the original in-process thread) or "worker"
    # (the separate worker service claims rows from crawl_runs). The default is
    # the old behaviour on purpose: flipping the env var back is the whole
    # rollback, with no deploy.
    crawl_runner: str = "thread"
    # The worker service. A free web service sleeps when nothing calls it, so
    # the enqueue pings it; the secret is what stops anyone else starting it.
    worker_url: str = ""
    worker_secret: str = ""
    # Auto-tick (parent, 2026-12-10): a crawl that is already running advances
    # a few pages on ordinary inbound traffic, so no scheduler outside Render
    # is needed. Off only in tests. Both numbers are env-tunable.
    crawl_autotick_enabled: bool = True
    crawl_tick_cooldown_s: float = 60
    crawl_tick_pages: int = 8
    worker_poll_s: int = 5
    worker_lease_s: int = 90
    # With an empty queue for this long the worker loop ends and lets the
    # service go back to sleep instead of billing minutes for nothing.
    worker_idle_exit_s: int = 120
    audit_budget_s: int = 240
    # A manual scan is the one a person is watching. The text checks that came
    # before the link pass used the whole 300s on a 1000-page project, and the
    # 6 that were left are the shared link-probe pass: 20 targets at 6s spacing
    # = ~120s by design, capped at link_probe_max_seconds_manual (150). So the
    # ceiling is 300 + 150 = 450, and a link check now gets its own allowance
    # instead of the 8s that cut it on every run (Fathi, item 76, 2026-12-05).
    audit_budget_s_manual: int = 450
    audit_check_timeout_s: int = 8   # one slow check is skipped, not the rest
    # The ceiling the audit itself may reach while it runs. Past it the run
    # stops in order, keeps what it measured and says why, instead of being
    # killed at 370MB with 993/1000 pages and 0/110 checks (item 89).
    audit_max_rss_mb: int = 350
    # Item 90 (2026-12-06): a pass that runs out of clock hands its unmeasured
    # checks to the next pass with a fresh budget, instead of skipping them. The
    # cap keeps one scan from running forever on a slow site.
    audit_max_passes: int = 3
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
    # The browser phase runs in a child process: on 512MB the audit is already
    # past the guard when the text checks end, so it cannot share a process with
    # Chromium (measured run 46, 2026-12-06).
    visual_subprocess: bool = True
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
