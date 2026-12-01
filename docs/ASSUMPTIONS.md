# ASSUMPTIONS — verified-unknowns log (per spec rule 6)

- **Title/meta pixel widths**: no font-metrics lib bundled in v1; widths in
  `app/core/audit/textwidth.py` are documented approximations (latin 6px,
  uppercase/digits 6-8px, Arabic 8px). Limits: title 580px, meta 920px.
- **JS rendering**: Playwright optional. Static fetch is the default; JS
  rendering is attempted only when the static HTML body looks empty (<50
  chars of text). Without Playwright installed the crawler stays static.
- **PDF**: generated via Playwright print-to-PDF only (correct Arabic
  shaping/bidi). Without Playwright, the report downloads as printable HTML.
- **SQLite in v1**; SQLAlchemy models avoid SQLite-only features so Postgres
  is a config change later (`DATABASE_URL`).
- **Platform auto-detect**: WordPress via `/wp-json/`; Salla/Zid/Shopify via
  homepage signatures. User can override. Signatures to be hardened with real
  store samples in Phase 3/5.
- **Health score formula** lives in `app/core/reports/report.py` (weights
  + per-severity caps). Documented, not magic.
- **Slow-page threshold**: 3000 ms total fetch time (lab-ish, our own fetch,
  not CrUX). PageSpeed/CrUX integration is Phase 2/8 when PAGESPEED_API_KEY
  is set.
- **Broken-link checking**: currently covers crawled internal URLs only.
  Outbound/external link checking is queued (needs a request budget).
- **Render Free hosting** (from main/Raafat research, Dec 1): ephemeral
  filesystem -> external Postgres needed on deploy; 512MB RAM is tight for
  Playwright; single-page rendering with memory flags.
- **LLM**: provider-agnostic interface only in Phase 1 (owner decision:
  API key only, no subscription linking; model from env). Generators in
  Phase 4. Budget: monthly token budget env var, hard stop (Phase 4).
- **Auth**: single admin via env credentials (v1). Multi-user/roles is
  Phase 7.
