# خطة بناء المرحلة 1 — SEO Agent
## Phase 1 Build Plan (foundation, crawler, technical audit, Arabic report)

## 1) شكل الريبو / Repo layout

```
seo-agent/
  app/
    main.py                 # FastAPI app (no public docs endpoints)
    config.py               # env settings (pydantic-settings)
    i18n.py + locales/      # ar.json + en.json — every UI string from catalogs
    db/
      session.py            # engine/session (SQLite v1, Postgres-ready)
      models.py             # all core tables (projects..llm_usage) — additive migrations later
      migrations/           # Alembic (wired, versions added as schema evolves)
    core/
      crawler/              # robots.py, sitemap.py, fetch.py (rate-limit + redirect chains),
                            # extract.py (selectolax/lexbor), detect.py (platform auto-detect),
                            # crawl.py (orchestrator; JS render only when static HTML empty)
      audit/
        base.py             # Check registry + Ctx
        textwidth.py        # pixel-width approximation (title 580px / meta 920px)
        checks/             # one file per check family, self-registered
        runner.py           # run_audit + diff_with_previous (re-crawl diffs)
      reports/              # RTL Arabic HTML report + PDF via Playwright print
      ai/llm.py             # provider-agnostic LLMClient interface (Phase 4 impl)
      connectors/base.py    # platform connector interface (Phase 3+)
      planner/ changes/     # Phase 2 / Phase 3 placeholders
    web/                    # routes, Jinja templates (RTL, logical CSS), static
  scripts/check_i18n.py     # CI: fails on any missing ar/en key
  tests/                    # 30 tests; audit-check coverage 97%
  docs/ASSUMPTIONS.md       # every uncertain external detail logged here
  Dockerfile + docker-compose.yml + .env.example
```

## 2) بيئة التطوير المحلية من غير VPS / Local dev without a VPS

- Python 3.11+ محلياً (أو 3.10 للتطوير)، `pip install -r requirements.txt`.
- SQLite ملف محلي — مفيش أي خدمة خارجية مطلوبة.
- Playwright اختياري: من غيره الكراولر static والتقرير HTML؛ معاه JS-rendering + PDF عربي سليم.
- تشغيل: `uvicorn app.main:app --reload` → http://localhost:8000
- اختبارات: `python -m pytest` + `python scripts/check_i18n.py`.
- موقع اختبار الكراولر: fixtures بـ respx (HTTP mocking) — مفيش زحف حقيقي في الاختبارات.

## 3) اللي هيتنشر بعدين / What gets deployed later

- Docker image واحد (Dockerfile موجود) على أي استضافة.
- المرشح الحالي حسب بحث الاستضافة المجانية (رأفت، 1 ديسمبر): **Render Free** —
  حساب اتعمل بالفعل على إيميل البراند؛ 512MB RAM وسleep بعد 15 دقيقة.
- عند النشر: نظام الملفات مؤقت على Render → قاعدة بيانات خارجية مجانية
  (Neon/Supabase) بدل SQLite، بس `DATABASE_URL` يتغير — الموديلات Postgres-ready.
- Playwright على 512MB: صفحة واحدة كل مرة + فلاجز تقليل الذاكرة + قفل المتصفح بعد كل مهمة.
- لو التجربة أثبتت ضعف Render: Oracle Always Free (محتاج كارت للتحقق — قرار أحمد)
  أو VPS Hostinger 4GB (موافق عليه مبدئياً، لا شراء بدون موافقة شراء صريحة).

## 4) قرارات أحمد المطبقة في التصميم

- مفتاح API فقط (مفيش ربط اشتراكات) → `LLM_PROVIDER/LLM_API_KEY/LLM_MODEL` في env، واجهة قابلة للتبديل.
- مزود AI قابل للتبديل (pluggable) → واجهة `LLMClient` + endpoint بأسلوب API/MCP في مرحلة 4+.
- الشات مفتوح من التسجيل → مفيش حاجة بتقفل الاستخدام الأول.
- عند خلاص الرصيد: رسالة "خلص رصيدك — راجع رصيدك عند مزوّد الخدمة" (مسجلة في `llm.py`).
- تجربة مجانية على حسابنا بحد صارم → `MONTHLY_TOKEN_BUDGET_DEFAULT` + hard stop (مرحلة 4).
- بوابة اعتماد لمحتوى AI → كل مخرجات AI تدخل change engine كـ proposed فقط (مراحل 3-4).
- مستوى الاستقلالية الافتراضي L1 (اقتراح بموافقة بشرية) حسب توصية المراجعة.

## 5) شروط قبول المرحلة 1 وحالتها

| الشرط | الحالة |
| --- | --- |
| هيكل مشروع + config + DB + auth (أدمن واحد) + Docker | ✅ |
| إضافة مشروع + اكتشاف منصة تلقائي | ✅ (اختبارات ووردبريس/سلة) |
| كراولر: robots.txt + sitemap + حد صفحات + rate limit + JS عند الحاجة | ✅ |
| 15+ فحص تقني مستقل ومختبَر | ✅ 20 فحص مسجل |
| تقرير HTML + PDF عربي RTL مجمّع حسب الخطورة مع شرح وإصلاح | ✅ HTML ✅ PDF (Playwright عند التوفر) |
| إعادة الفحص تعرض فروق المشاكل (جديد/اتصلح) | ✅ مختبَر |
| تغطية اختبارات الفحوص >80% | ✅ 97% على حزمة الفحص |
| زحف موقع 500 صفحة | ✅ يعمل بحد MAX_CRAWL_PAGES (اختبار مقلّد؛ تجربة حية عند أول مشروع حقيقي) |
| ثنائي اللغة: واجهة + تقرير + صفر مفاتيح ناقصة | ✅ check_i18n + اختبار |
