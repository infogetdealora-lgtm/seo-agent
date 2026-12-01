# SEO Agent — سيو إيجنت

مدير SEO تنفيذي للمتاجر: يفحص، يرتّب الأولويات، يقترح إصلاحات، يطبّق المعتمد بأمان، يتابع النتايج، ويقدّم تقارير بالعربي.
An executive SEO manager for online stores: audit, prioritize, propose, apply approved fixes safely, monitor, report in Arabic.

## التشغيل محلياً / Local dev

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install playwright && playwright install --with-deps chromium  # optional: JS render + PDF
cp .env.example .env   # عدّل القيم / edit values
uvicorn app.main:app --reload
# http://localhost:8000  (login: ADMIN_EMAIL / ADMIN_PASSWORD from .env)
```

## Docker

```bash
docker compose up --build
```

## المراحل / Phases

- ✅ Phase 1: foundation, crawler, technical audit, Arabic report (this repo state)
- ⏳ Phase 2: Google Search Console + weekly task list
- ⏳ Phase 3: change engine + WordPress connector
- … phases 4-13 per spec (see docs/ASSUMPTIONS.md and the spec files)

## قواعد غير قابلة للتفاوض / Non-negotiables

1. No store write without an approved change record (before/after/reason/approver/timestamp/rollback).
2. Dry-run is the default; applying is explicit.
3. Free/open-source dependencies only; WordPress via core REST API + Application Passwords.
4. Secrets encrypted at rest (Fernet), never logged.
5. Built phase by phase; each phase ends with passing tests + acceptance.
6. Uncertain external API detail -> docs/ASSUMPTIONS.md, never silent guessing.
7. The whole product is bilingual (ar default + en): UI, reports, emails, AI outputs, docs.
