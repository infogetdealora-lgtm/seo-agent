"""Search & social visibility checks (Ahmed's standing goal: appear in Google
and social/video search). Five checks over extras["vis"] captured at crawl
time. Pages crawled before the signals existed (no "vis" key) are skipped,
never guessed. noindex pages are skipped: they are not meant to be found."""
from urllib.parse import urlsplit

from ..base import register, Check

_ARTICLE_TYPES = {"Article", "NewsArticle", "BlogPosting", "TechArticle"}
_PRODUCT_TYPES = {"Product", "Offer", "AggregateOffer"}
_ORG_TYPES = {"Organization", "WebSite", "LocalBusiness", "Corporation", "Person"}
_VIDEO_TYPES = {"VideoObject"}


def _vis_pages(ctx):
    for p in ctx.ok_pages:
        vis = (p.extras or {}).get("vis")
        if vis is None or not p.url:
            continue
        if "noindex" in (p.robots_meta or "").lower():
            continue
        yield p, vis


def _is_home(url: str, final_url: str = "") -> bool:
    if final_url and final_url != url:
        # a URL that redirects to the root counts as the home page
        url = final_url if _is_home(final_url) else url
    parts = [x for x in urlsplit(url).path.split("/") if x]
    return not parts or (len(parts) == 1 and parts[0] in ("en", "ar"))


def _issue(check_id, severity, p, **details):
    return {"check_id": check_id, "severity": severity, "page_id": p.id,
            "details": dict({"url": p.url}, **details)}


def run(ctx):
    out = []
    for p, v in _vis_pages(ctx):
        # 1. Open Graph / Twitter card: link previews on every social platform
        missing = [k for k, label in (("og_title", "og:title"),
                                      ("og_description", "og:description"),
                                      ("og_image", "og:image"),
                                      ("twitter_card", "twitter:card")) if not v.get(k)]
        # og:image must be an absolute URL (crawlers do not resolve relative ones)
        if v.get("og_image") and v.get("og_image_abs") is False:
            missing.append("og_image_not_absolute")
        if missing:
            # a lone missing twitter:card is a lighter warning (platforms fall back to OG)
            sev = "low" if missing == ["twitter_card"] else "medium"
            out.append(_issue("og_twitter_missing", sev, p, missing=missing))
        # 2. Mobile viewport: Google indexes mobile-first
        if not v.get("viewport"):
            out.append(_issue("viewport_missing", "high", p))
        # 3. lang/dir: wrong or missing declarations break Arabic/English targeting
        lang = (v.get("html_lang") or "").lower()
        direction = v.get("html_dir") or ""
        problem = None
        if not lang:
            problem = "lang_missing"
        elif lang.startswith("ar") and direction != "rtl":
            problem = "arabic_without_rtl"
        elif not lang.startswith(("ar", "he", "fa", "ur")) and direction == "rtl":
            problem = "rtl_on_ltr_language"
        else:
            path = urlsplit(p.url).path
            seg = path.split("/")[1] if path.count("/") >= 1 else ""
            if seg in ("en", "ar") and not lang.startswith(seg):
                problem = "lang_differs_from_url_section"
        if problem:
            out.append(_issue("lang_dir_mismatch", "medium", p, problem=problem,
                              lang=v.get("html_lang") or "", dir=direction))
        # 4. Schema matching the content type (Article / Product / FAQ)
        types = set(v.get("schema_types") or [])
        expected = []
        if (v.get("og_type") == "article" or v.get("has_article_meta")) \
                and not (types & _ARTICLE_TYPES):
            expected.append("Article")
        if v.get("og_type") in ("product", "og:product") and not (types & _PRODUCT_TYPES):
            expected.append("Product")
        if len((p.extras or {}).get("faq_pairs") or []) >= 2 and "FAQPage" not in types:
            expected.append("FAQPage")
        if expected:
            out.append(_issue("schema_type_missing", "medium", p, expected=expected,
                              found=sorted(types)))
        # 5. Entity signals: sameAs on the home page, VideoObject for videos
        if _is_home(p.url, getattr(p, "final_url", "") or "") and not (types & _ORG_TYPES and v.get("has_sameas")):
            out.append(_issue("sameas_missing", "medium", p, found=sorted(types)))
        if v.get("has_video") and not (types & _VIDEO_TYPES):
            out.append(_issue("video_schema_missing", "medium", p))
    return out


register(Check("og_twitter_missing", "medium", "وسوم المعاينة الاجتماعية ناقصة (OG/Twitter)", "Social preview tags missing (OG/Twitter)",
               "الصفحة بدون og:title/og:description/og:image أو twitter:card، فروابطها بتظهر بلا صورة أو عنوان واضح عند المشاركة على السوشيال.",
               "The page lacks og:title/og:description/og:image or twitter:card, so shared links show no clear title or image.",
               "أضف وسوم Open Graph وTwitter Card بعنوان ووصف وصورة مناسبة.",
               "Add Open Graph and Twitter Card tags with a proper title, description and image.", run))
register(Check("viewport_missing", "high", "وسم viewport مفقود", "Viewport meta tag missing",
               "جوجل بيفهرس النسخة الموبايل أولًا، والصفحة بدون وسم viewport بتتعامل كصفحة غير متوافقة مع الموبايل.",
               "Google indexes mobile-first; a page without a viewport meta tag is treated as not mobile-friendly.",
               "أضف <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.",
               "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.", run))
register(Check("lang_dir_mismatch", "medium", "lang/dir غير مطابق", "lang/dir mismatch",
               "لغة الصفحة أو اتجاهها (rtl/ltr) ناقص أو لا يطابق لغة المحتوى أو قسم الرابط (/ar /en).",
               "The page language or direction (rtl/ltr) is missing or does not match the content language or URL section (/ar /en).",
               "اضبط lang وdir على وسم html: العربية lang=ar dir=rtl، الإنجليزية lang=en dir=ltr.",
               "Set lang and dir on the html tag: Arabic lang=ar dir=rtl, English lang=en dir=ltr.", run))
register(Check("schema_type_missing", "medium", "نوع البيانات المنظمة لا يطابق المحتوى", "Schema type does not match content",
               "الصفحة تبدو مقال أو منتج أو أسئلة شائعة لكن بدون JSON-LD من النوع المناسب (Article/Product/FAQPage).",
               "The page looks like an article, product or FAQ but has no matching JSON-LD (Article/Product/FAQPage).",
               "أضف JSON-LD بالنوع المناسب وتأكد إنه يطابق المحتوى الظاهر.",
               "Add JSON-LD of the right type and make sure it matches the visible content.", run))
register(Check("sameas_missing", "medium", "الصفحة الرئيسية بدون sameAs", "Home page without sameAs",
               "الصفحة الرئيسية بدون Organization/WebSite يحمل sameAs يربط الكيان بحساباته على السوشيال، وده بيضعف ظهور العلامة ككيان.",
               "The home page has no Organization/WebSite JSON-LD with sameAs linking the brand to its social profiles, weakening entity visibility.",
               "أضف Organization JSON-LD فيه sameAs بروابط الحسابات الرسمية فقط.",
               "Add Organization JSON-LD with sameAs listing the official profile URLs only.", run))
register(Check("video_schema_missing", "medium", "فيديو بدون VideoObject", "Video without VideoObject schema",
               "الصفحة فيها فيديو (video/YouTube/Vimeo/TikTok) بدون VideoObject، فبيقل ظهوره في نتائج الفيديو.",
               "The page embeds a video (video/YouTube/Vimeo/TikTok) without VideoObject schema, reducing video-result visibility.",
               "أضف VideoObject بالاسم والوصف والصورة المصغرة وتاريخ الرفع.",
               "Add VideoObject with name, description, thumbnail and upload date.", run))
