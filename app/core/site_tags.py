"""Measurement tags on Zuhoor's own pages (T1 GA4, T2 GTM).

IDs come from settings (env SITE_GA4_ID / SITE_GTM_ID). An empty or invalid ID
renders nothing, so shipping this code changes no page until an ID is set.
If a GTM container is set, GA4 is not injected directly (GTM owns it), which
avoids double counting.
"""
from __future__ import annotations

import re

from markupsafe import Markup

GA4_RE = re.compile(r"^G-[A-Z0-9]{4,20}$")
GTM_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")


def _clean(value: str) -> str:
    return (value or "").strip().upper().replace(" ", "")


def normalize_gtm(value: str) -> str:
    text = _clean(value)
    return text if GTM_RE.match(text) else ""


def normalize_ga4(value: str) -> str:
    text = _clean(value)
    return text if GA4_RE.match(text) else ""


def _ids(settings=None) -> tuple[str, str]:
    if settings is None:
        from app.config import get_settings
        settings = get_settings()
    return (normalize_ga4(getattr(settings, "site_ga4_id", "")),
            normalize_gtm(getattr(settings, "site_gtm_id", "")))


# GA4 is injected after the load event instead of in the head: in the head it
# competes with the first paint (measured on the landing page, 275ms of
# main-thread scripting, and Lighthouse's simulated LCP moved 2.8s -> 4.5s with
# nothing else changed). The pageview still goes out, because gtag() only
# queues into dataLayer and gtag.js replays the queue when it arrives.
# Rollback is this one line: set it to False and the tag sits in the head again.
GA4_AFTER_LOAD = True


def head_snippet(settings=None) -> Markup:
    ga4, gtm = _ids(settings)
    if gtm:
        return Markup(
            "<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':"
            "new Date().getTime(),event:'gtm.js'});var f=d.getElementsByTagName(s)[0],"
            "j=d.createElement(s),dl=l!='dataLayer'?'&l='+l:'';j.async=true;j.src="
            "'https://www.googletagmanager.com/gtm.js?id='+i+dl;f.parentNode.insertBefore(j,f);"
            "})(window,document,'script','dataLayer','" + gtm + "');</script>")
    if ga4 and not GA4_AFTER_LOAD:
        return Markup(
            '<script async src="https://www.googletagmanager.com/gtag/js?id=' + ga4 + '"></script>'
            "<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
            "gtag('js',new Date());gtag('config','" + ga4 + "');</script>")
    if ga4:
        return Markup(
            "<script>(function(){function go(){"
            "window.dataLayer=window.dataLayer||[];"
            "function gtag(){dataLayer.push(arguments);}"
            "window.gtag=gtag;gtag('js',new Date());gtag('config','" + ga4 + "');"
            "var s=document.createElement('script');s.async=true;"
            "s.src='https://www.googletagmanager.com/gtag/js?id=" + ga4 + "';"
            "document.head.appendChild(s);}"
            "if(document.readyState==='complete'){go();}"
            "else{window.addEventListener('load',go);}})();</script>")
    return Markup("")


def body_snippet(settings=None) -> Markup:
    _, gtm = _ids(settings)
    if not gtm:
        return Markup("")
    return Markup('<noscript><iframe src="https://www.googletagmanager.com/ns.html?id=' + gtm +
                  '" height="0" width="0" style="display:none;visibility:hidden"></iframe></noscript>')
