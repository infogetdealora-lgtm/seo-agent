# Phase 2 — AI visibility inside the Zuhoor engine

Status: planned, starts after Phase 1 closeout (search-volume layer live + repo complete).
Owner: SEO app developer. Every check must print a number and a reason, and roll into the client report.

Existing pieces we build on (do not duplicate):
- `app/core/ai_bots.py` — bot registry (robots token + UA substring) for GPTBot, ChatGPT-User, OAI-SearchBot, PerplexityBot, CCBot, Applebot-Extended and others.
- `app/core/geo/crawlers.py` — robots.txt reader (RFC 9309 longest-match) and per-bot verdicts.
- `app/core/geo/llms_txt.py` — llms.txt generation (`select_pages`, sitemap-driven).
- `app/core/crawler/fetch.py`, `app/core/crawler/extract.py` — one-shot fetch + title/canonical extraction.
- `app/core/reports/categories.py` — where a new category is registered so it lands in the client report.

## 2.1 Bot parity probe (is the AI bot seeing the page Googlebot sees?)

For each of GPTBot, OAI-SearchBot, PerplexityBot, CCBot, ChatGPT-User, Applebot-Extended, and Googlebot as the control, request the page with that UA and record: HTTP status, final URL after redirects, content length (bytes and text words), `<title>`, and `X-Robots-Tag`.

Output per page: a table of 7 rows plus one verdict, `same_as_googlebot` = true only when status, title and word count (±10%) all match Googlebot. Any bot that gets a different status (403/429), a shorter body (JS-only shell), or a different title is listed with the reason.
Number shown: "N of 6 AI bots see the same page as Googlebot", plus the per-bot delta.
Cost note: 7 requests per page, sequential, capped by the crawl budget; reuse the 2MB HTML cap.

## 2.2 llms.txt presence and completeness

- Present? (200 on `/llms.txt`, content type text/plain, parsed into sections).
- Completeness: distinct URLs listed in llms.txt vs distinct URLs in the project sitemap.
- Numbers: `listed` / `in_sitemap` / `missing` and `coverage % = listed / in_sitemap`.
- A file that exists but lists 0 URLs is "present, empty", not "complete".

## 2.3 Canonical and redirect chain health

Follow the chain for each crawled URL, method HEAD then GET fallback, max 10 hops:
- one 301 (or 308) that unifies the URL shape, then 200 → `healthy`.
- 0 redirects but canonical points elsewhere → `canonical_mismatch` (warn, with both URLs).
- 2+ hops, or a chain that returns to an earlier URL → `loop` (error, with the full hop list).
- 200 with no canonical at all → `no_canonical` (info).
Numbers: healthy / mismatch / loop / missing counts per project.

## 2.4 data-nosnippet on real content

Flag `data-nosnippet` (attribute or `<span class="nosnippet">`) only when it sits on content nodes: paragraphs, list items, table cells, headings inside `main`/`article`. Ignore it on cookie banners, consent layers, nav, footer and anything inside `[role=dialog]` or `[id*=cookie]`/`[class*=cookie]`.
Numbers: pages with content-level nosnippet, and the count of ignored banner-level hits (so the noise is visible).

## Rollout order and tests

Each item ships with an automated test that fails when a number appears without its source:
1. 2.1 probe (new `app/core/geo/bot_parity.py` + fixture with 7 recorded responses).
2. 2.2 coverage (extend `llms_txt.py`, count vs sitemap; test with a 10-URL sitemap and a 4-URL llms.txt → 40%).
3. 2.3 redirect/canonical chain (fixture chain 301→301→200 must report `loop`-class length 3, not healthy).
4. 2.4 nosnippet classifier (fixture page with one banner-level and one paragraph-level hit → 1 warning, 1 ignored).

All four register under one report category "الظهور في الذكاء الاصطناعي" with the AR/EN strings in `app/locales/`.
No deploy until the full suite is green and Dr. Ahmed approves the preview (standing rule).
