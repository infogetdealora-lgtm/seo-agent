"""Link-check probe fixture (Kareem's live-verification site, 2026-12-02).

Tiny public HTML pages under /en/probe-fixture and /ar/probe-fixture that
exercise Sherif's weekly link checks (app/core/audit/checks/arabic_links.py)
against controlled, known outcomes. URLs carry no trailing slash: the app-wide
trailing_slash_redirect middleware 301s "/x/" -> "/x", and the checks normalize
trailing slashes anyway.

- /en/probe-fixture            declares hreflang ar -> كوبونات-نون (page 3)
    link a: /ar/probe-fixture/كوبونات-نون      200, canonical == link  -> clean
    link b: /ar/probe-fixture/خصم-نمشي         200, canonical مختلف     -> arabic_slug_mismatch
    link c: /ar/probe-fixture/عرض-منتهي         404                     -> arabic_link_dead
    link d: /en/probe-fixture/no-hreflang       200                     -> crawls page 2
- /en/probe-fixture/no-hreflang  NO hreflang ar (canonical-reference path)
    link e: /ar/probe-fixture/كوبونات-نمشي     200, canonical == link  -> clean
    link f: /ar/probe-fixture/خصم-نمشي         200, canonical مختلف     -> arabic_slug_mismatch
    link g: /en/probe-fixture/missing-en        404                     -> internal_broken_link
    link h: /ar/probe-fixture/كوبونات-نون/     301 -> landing == link   -> clean (301 branch)
- /ar/probe-fixture/كوبونات-نون  200, canonical self, hreflang ar self + en
- /ar/probe-fixture/كوبونات-نمشي 200, canonical self
- /ar/probe-fixture/خصم-نمشي     200, canonical -> كوبونات-نمشي (slug differs)
- /ar/probe-fixture/عرض-منتهي     not routed -> app 404 handler (check A dead)
- /en/probe-fixture/missing-en   not routed -> app 404 handler (check B)

Expected crawl verdicts: arabic_link_dead x1, arabic_slug_mismatch x2,
internal_broken_link x1, link_unverified x0, the rest clean. Test-only pages:
noindex and clearly labelled; never linked from the real app UI.
"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_HEAD = ('<!doctype html><html lang="{lang}" dir="{dir}"><head><meta charset="utf-8">'
         '<meta name="robots" content="noindex,nofollow">'
         '<title>{title}</title>{extra}</head><body>'
         '<h1>{title}</h1><p>Zuhoor link-check probe fixture — test only, not real content.</p>')
_TAIL = '</body></html>'

_EN = "/en/probe-fixture"
_EN_NOHL = "/en/probe-fixture/no-hreflang"
_AR_NOON = "/ar/probe-fixture/كوبونات-نون"
_AR_NAMSHI = "/ar/probe-fixture/كوبونات-نمشي"
_AR_NAMSHI_BAD = "/ar/probe-fixture/خصم-نمشي"
_AR_DEAD = "/ar/probe-fixture/عرض-منتهي"
_EN_DEAD = "/en/probe-fixture/missing-en"


def _page(lang, dir_, title, extra_head, body_links):
    lis = "".join(f'<li><a href="{href}">{text}</a></li>' for href, text in body_links)
    html = _HEAD.format(lang=lang, dir=dir_, title=title, extra=extra_head) + \
        "<ul>" + lis + "</ul>" + _TAIL
    return HTMLResponse(html, headers={"X-Robots-Tag": "noindex, nofollow"})


@router.get(_EN, response_class=HTMLResponse, include_in_schema=False)
def probe_fixture_en():
    extra = (f'<link rel="canonical" href="{_EN}">'
             f'<link rel="alternate" hreflang="en" href="{_EN}">'
             f'<link rel="alternate" hreflang="ar" href="{_AR_NOON}">')
    return _page("en", "ltr", "Probe fixture EN index", extra, [
        (_AR_NOON, "كوبونات نون (correct Arabic permalink)"),
        (_AR_NAMSHI_BAD, "خصم نمشي (wrong slug: canonical is كوبونات-نمشي)"),
        (_AR_DEAD, "عرض منتهي (dead Arabic link, 404)"),
        (_EN_NOHL, "EN subpage without hreflang"),
    ])


@router.get(_EN_NOHL, response_class=HTMLResponse, include_in_schema=False)
def probe_fixture_en_no_hreflang():
    extra = f'<link rel="canonical" href="{_EN_NOHL}">'
    return _page("en", "ltr", "Probe fixture EN no-hreflang", extra, [
        (_AR_NAMSHI, "كوبونات نمشي (correct: matches target canonical)"),
        (_AR_NAMSHI_BAD, "خصم نمشي (wrong slug vs target canonical)"),
        (_EN_DEAD, "Missing EN page (dead internal link, 404)"),
        (_AR_NOON + "/", "كوبونات نون بسلاش زائدة (301 -> landing)"),
        (_EN, "Back to fixture index"),
    ])


@router.get(_AR_NOON, response_class=HTMLResponse, include_in_schema=False)
def probe_fixture_ar_noon():
    extra = (f'<link rel="canonical" href="{_AR_NOON}">'
             f'<link rel="alternate" hreflang="ar" href="{_AR_NOON}">'
             f'<link rel="alternate" hreflang="en" href="{_EN}">')
    return _page("ar", "rtl", "كوبونات نون — صفحة تجريبية", extra, [
        (_EN, "English fixture index"),
    ])


@router.get(_AR_NAMSHI, response_class=HTMLResponse, include_in_schema=False)
def probe_fixture_ar_namshi():
    extra = (f'<link rel="canonical" href="{_AR_NAMSHI}">'
             f'<link rel="alternate" hreflang="en" href="{_EN_NOHL}">')
    return _page("ar", "rtl", "كوبونات نمشي — صفحة تجريبية", extra, [
        (_EN_NOHL, "English no-hreflang fixture"),
    ])


@router.get(_AR_NAMSHI_BAD, response_class=HTMLResponse, include_in_schema=False)
def probe_fixture_ar_namshi_bad_slug():
    # Reachable page whose CANONICAL slug differs from this URL's slug:
    # linking here must surface arabic_slug_mismatch (high), never a 404.
    extra = f'<link rel="canonical" href="{_AR_NAMSHI}">'
    return _page("ar", "rtl", "خصم نمشي — سلَج قديم (canonical مختلف)", extra, [
        (_AR_NAMSHI, "السلَج الصحيح: كوبونات نمشي"),
    ])
