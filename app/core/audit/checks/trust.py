"""Trust-layer checks: About, Contact, byline, and visible dates.

The rules behind these checks are the trust rules of the knowledge base
(R97-R109, from the Search Quality Rater Guidelines): a site has to say who is
behind it, how to reach it, who wrote a page, and when it was published or
updated.

Two outcomes are kept apart on purpose. «ناقص» means the crawl saw enough of the
site to know the thing is absent. «لا يمكن التحديد» means the crawl cannot answer
the question, and it is reported as its own check id instead of being folded
into a missing signal: a five-page crawl that finds no About page has not proved
there is none, and a page that is not an article is not expected to carry a
byline at all. No guessing in either direction.
"""
from urllib.parse import unquote, urlparse

from ..base import register, Check
from app.core.crawler.extract import ABOUT_PATH_RE, CONTACT_PATH_RE

# Below this many crawled pages a site-level judgement (does an About page
# exist?) is not supportable, so the result is "cannot tell" rather than
# "missing".
MIN_PAGES_FOR_SITE_JUDGEMENT = 5

ARTICLE_TYPES = {"Article", "NewsArticle", "BlogPosting", "TechArticle",
                 "Report", "ScholarlyArticle", "AnalysisNewsArticle"}

# Entity markup: the machine-readable answer to «who is behind this site».
# Google reads it for the knowledge panel and site name, and answer engines
# read it to decide whose words they are quoting.
ENTITY_TYPES = {"Organization", "LocalBusiness", "Store", "OnlineStore",
                "Corporation", "ProfessionalService", "Restaurant",
                "MedicalBusiness", "LegalService", "WebSite"}
LOCAL_TYPES = {"LocalBusiness", "Store", "OnlineStore", "Corporation",
               "ProfessionalService", "Restaurant", "MedicalBusiness",
               "LegalService"}
ENTITY_REQUIRED = {"Organization": ("name", "url"),
                   "WebSite": ("name", "url")}
LOCAL_REQUIRED = ("name", "address")


def _path(url: str) -> str:
    return unquote(urlparse(url or "").path or "")


def _extras(page) -> dict:
    return getattr(page, "extras", None) or {}


def _trust(page) -> dict:
    return _extras(page).get("trust") or {}


def _home(ctx):
    """The page the site is judged by: the root page, else the shallowest."""
    for page in ctx.ok_pages:
        if _path(page.url) in ("", "/", "/index.html", "/index.php"):
            return page
    if not ctx.ok_pages:
        return None
    return min(ctx.ok_pages, key=lambda p: (_path(p.url).count("/"), len(p.url)))


def _is_article(page) -> bool:
    """A page that a byline and a date are expected on."""
    vis = _extras(page).get("vis") or {}
    if ARTICLE_TYPES & set(vis.get("schema_types") or []):
        return True
    if vis.get("has_article_meta"):
        return True
    headings = len(_extras(page).get("headings") or [])
    return (page.word_count or 0) >= 500 and headings >= 2


def _nodes(value, depth: int = 0):
    """Every JSON-LD node in a page's markup, nested ones included."""
    if depth > 6:
        return
    if isinstance(value, list):
        for item in value:
            yield from _nodes(item, depth + 1)
        return
    if not isinstance(value, dict):
        return
    if "__invalid__" not in value:
        yield value
    for item in value.values():
        if isinstance(item, (list, dict)):
            yield from _nodes(item, depth + 1)


def _types(node) -> set[str]:
    raw = node.get("@type")
    raw = raw if isinstance(raw, list) else [raw]
    return {t for t in raw if isinstance(t, str)}


def _entity_pages(ctx) -> list[tuple]:
    """(page, node) for every page that carries an Organization-ish node."""
    found = []
    for page in ctx.ok_pages:
        for node in _nodes(getattr(page, "schema_json", None) or []):
            if _types(node) & ENTITY_TYPES:
                found.append((page, node))
    return found


def _missing_properties(node) -> list[str]:
    types = _types(node)
    required = []
    if types & LOCAL_TYPES:
        required.extend(LOCAL_REQUIRED)
    for t in types:
        required.extend(ENTITY_REQUIRED.get(t, ()))
    missing = []
    for prop in required:
        value = node.get(prop)
        if value in (None, "", [], {}):
            missing.append(prop)
    return sorted(set(missing))


def _entity_issues(ctx, home) -> list[dict]:
    found = _entity_pages(ctx)
    if not found:
        if len(ctx.ok_pages) < MIN_PAGES_FOR_SITE_JUDGEMENT:
            return [{"check_id": "trust_entity_unknown", "severity": "info",
                     "page_id": home.id,
                     "details": {"pages_crawled": len(ctx.ok_pages),
                                 "minimum": MIN_PAGES_FOR_SITE_JUDGEMENT}}]
        return [{"check_id": "trust_entity_missing", "severity": "high",
                 "page_id": home.id,
                 "details": {"pages_crawled": len(ctx.ok_pages),
                             "looked_for": sorted(ENTITY_TYPES)}}]

    out: list[dict] = []
    home_path = _path(home.url)
    on_home = [(p, n) for p, n in found if p.id == home.id]
    if not on_home:
        out.append({"check_id": "trust_entity_off_home", "severity": "medium",
                    "page_id": home.id,
                    "details": {"home": home.url,
                                "entity_pages": sorted({p.url for p, _ in found})[:5]}})
    reported = set()
    thin = set()
    for page, node in found:
        if page.id not in thin and not node.get("logo") and not node.get("sameAs"):
            thin.add(page.id)
            out.append({"check_id": "trust_entity_thin", "severity": "low",
                        "page_id": page.id,
                        "details": {"url": page.url, "types": sorted(_types(node)),
                                    "missing": ["logo", "sameAs"]}})
        missing = _missing_properties(node)
        if missing and page.id not in reported:
            reported.add(page.id)
            out.append({"check_id": "trust_entity_incomplete", "severity": "medium",
                        "page_id": page.id,
                        "details": {"url": page.url, "types": sorted(_types(node)),
                                    "missing": missing}})
    return out


def _site_issues(ctx, home) -> list[dict]:
    out: list[dict] = []
    # A capped crawl has not seen the whole site: an about or contact page can
    # sit just outside the pages this run fetched. That is "cannot tell", not
    # "missing" (measured 2026-12-10 on project 20: /about-us/ answers 200 and
    # the scan still called it missing on a 40-of-40 partial crawl).
    small = (len(ctx.ok_pages) < MIN_PAGES_FOR_SITE_JUDGEMENT
             or bool(getattr(ctx, "partial_crawl", False)))

    about_pages = [p for p in ctx.ok_pages if ABOUT_PATH_RE.search(_path(p.url))]
    if about_pages:
        linked = any(ABOUT_PATH_RE.search(_path(url))
                     for url in (home.internal_links or []))
        if not linked:
            out.append({"check_id": "trust_about_unlinked", "severity": "medium",
                        "page_id": home.id,
                        "details": {"home": home.url,
                                    "about": [p.url for p in about_pages][:3]}})
    elif small:
        out.append({"check_id": "trust_about_unknown", "severity": "info",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages),
                                "minimum": MIN_PAGES_FOR_SITE_JUDGEMENT}})
    else:
        out.append({"check_id": "trust_about_missing", "severity": "high",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages)}})

    contact_pages = [p for p in ctx.ok_pages if CONTACT_PATH_RE.search(_path(p.url))]
    if contact_pages:
        methods = sorted({m for p in contact_pages
                          for m in (_trust(p).get("contact_methods") or [])})
        if not methods:
            out.append({"check_id": "trust_contact_no_method", "severity": "high",
                        "page_id": contact_pages[0].id,
                        "details": {"contact": [p.url for p in contact_pages][:3],
                                    "methods": []}})
    elif small:
        out.append({"check_id": "trust_contact_unknown", "severity": "info",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages),
                                "minimum": MIN_PAGES_FOR_SITE_JUDGEMENT}})
    else:
        out.append({"check_id": "trust_contact_missing", "severity": "high",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages)}})
    return out


def _page_issues(ctx, home) -> list[dict]:
    out: list[dict] = []
    articles = [p for p in ctx.ok_pages if _is_article(p)]
    for page in articles:
        if not _trust(page).get("author"):
            out.append({"check_id": "trust_author_missing", "severity": "medium",
                        "page_id": page.id,
                        "details": {"url": page.url, "words": page.word_count}})
        extras = _extras(page)
        published = extras.get("date_published")
        updated = extras.get("date_modified") or extras.get("has_update_date")
        if not published and not updated:
            out.append({"check_id": "trust_date_missing", "severity": "medium",
                        "page_id": page.id,
                        "details": {"url": page.url, "words": page.word_count}})
    if home is not None and not articles:
        out.append({"check_id": "trust_author_unknown", "severity": "info",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages)}})
        out.append({"check_id": "trust_date_unknown", "severity": "info",
                    "page_id": home.id,
                    "details": {"pages_crawled": len(ctx.ok_pages)}})
    return out


def run(ctx):
    home = _home(ctx)
    if home is None:
        return []
    return (_site_issues(ctx, home) + _entity_issues(ctx, home)
            + _page_issues(ctx, home))


register(Check("trust_about_missing", "high", "لا توجد صفحة «من نحن»",
               "No About page",
               "الموقع لا يحتوي صفحة تعرّف بمن يقف خلفه؛ وهي أول ما ينظر إليه أي تقييم للثقة (E-E-A-T).",
               "The site has no page that says who is behind it, the first thing a trust assessment looks for.",
               "أنشئ صفحة «من نحن» تتضمن الاسم والجهة والخبرة، واربطها من القائمة الرئيسية.",
               "Add an About page with who you are and your credentials, linked from the main menu.", run))

register(Check("trust_about_unlinked", "medium", "صفحة «من نحن» غير مربوطة",
               "About page is not linked",
               "الصفحة موجودة لكن لا يوجد رابط لها من الصفحة الرئيسية، فلا يصل إليها المستخدم (ولا الزاحف).",
               "The About page exists but nothing on the home page links to it.",
               "ضيف رابط «من نحن» في القائمة أو الفوتر.",
               "Link the About page from the menu or the footer.", run))

register(Check("trust_about_unknown", "info", "لا يمكن تحديد صفحة «من نحن»",
               "Cannot determine the About page",
               "الزحف صغير جدًا (أقل من 5 صفحات)، فلا يمكن الحكم على وجود الصفحة من عدمه. ولا نخمّن.",
               "The crawl is too small to say whether an About page exists. This is not counted as missing.",
               "اعمل فحص كامل للموقع، أو أضف الصفحة يدويًا لو موجودة.",
               "Run a fuller crawl, or add the page if it exists.", run))

register(Check("trust_contact_missing", "high", "لا توجد صفحة تواصل",
               "No Contact page",
               "لا توجد صفحة تواصل: العميل لا يعرف كيف يصل إليك، وهذا من أضعف إشارات الثقة.",
               "There is no Contact page, so nobody can tell how to reach you.",
               "أنشئ صفحة تواصل تتضمن بريدًا أو هاتفًا أو نموذجًا، واربطها من كل صفحة.",
               "Add a Contact page with an email, phone or form, linked from every page.", run))

register(Check("trust_contact_no_method", "high", "صفحة التواصل بلا وسيلة تواصل",
               "Contact page has no way to get in touch",
               "صفحة التواصل موجودة لكن لا يوجد عليها بريد ولا هاتف ولا نموذج، فلا تؤدي الغرض.",
               "The Contact page exists but carries no email, phone or form.",
               "ضيف إيميل أو رقم تليفون أو فورم على الصفحة.",
               "Add an email, a phone number or a form to the page.", run))

register(Check("trust_contact_unknown", "info", "لا يمكن تحديد صفحة التواصل",
               "Cannot determine the Contact page",
               "الزحف صغير جدًا، فلا يمكن الحكم على وجود صفحة التواصل من عدمه.",
               "The crawl is too small to say whether a Contact page exists.",
               "اعمل فحص كامل للموقع.", "Run a fuller crawl.", run))

register(Check("trust_author_missing", "medium", "مقال بلا اسم كاتب",
               "Article without an author",
               "صفحة مقالية بلا اسم كاتب؛ لا تُقرأ الخبرة دون اسم وبروفايل.",
               "An article-shaped page names no author, so its expertise cannot be read.",
               "أضف اسم الكاتب في الماركب وفي الصفحة، واربطه ببروفايل يوضح خبرته.",
               "Name the author in the markup and on the page, linked to a profile with their credentials.", run))

register(Check("trust_author_unknown", "info", "لا يمكن تحديد الكاتب",
               "Cannot determine the author",
               "الزحف لا يحتوي صفحات مقالية، فلا توجد صفحة كان يُفترض أن تحمل اسم كاتب.",
               "The crawl found no article-shaped pages, so no page was expected to carry a byline.",
               "إذا كان الموقع يحتوي مقالات، فتحقق من وصول الزحف إليها.", "If the site has articles, check the crawl reached them.", run))

register(Check("trust_date_missing", "medium", "تاريخ نشر أو تحديث غير ظاهر",
               "No visible publish or update date",
               "صفحة مقالية بلا تاريخ نشر ولا تحديث؛ التازة جزء من تقييم الجودة.",
               "An article-shaped page shows no publish or update date; freshness is part of a quality assessment.",
               "أضف تاريخ النشر والتحديث في الماركب وفي الصفحة.",
               "Add published and updated dates in the markup and on the page.", run))

register(Check("trust_date_unknown", "info", "لا يمكن تحديد التاريخ",
               "Cannot determine the date",
               "لا توجد صفحات مقالية في الزحف، فلا يوجد تاريخ كان متوقعًا.",
               "The crawl found no article-shaped pages, so no date was expected.",
               "إذا كان الموقع يحتوي مقالات، فتحقق من وصول الزحف إليها.", "If the site has articles, check the crawl reached them.", run))

register(Check("trust_entity_missing", "high", "لا توجد بيانات كيان للموقع",
               "No entity markup",
               "لا يوجد Organization ولا LocalBusiness ولا WebSite في أي صفحة، فجوجل ومحركات الإجابة "
               "لا تعرف من صاحب الموقع. وهذا أساس الثقة التقنية في طبقة الكيان.",
               "No Organization, LocalBusiness or WebSite markup anywhere, so Google and answer engines cannot tell who runs the site.",
               "أضف Organization (أو LocalBusiness إذا كان هناك مكان فعلي) في JSON-LD على الصفحة الرئيسية.",
               "Add Organization (or LocalBusiness with a physical location) as JSON-LD on the home page.", run))

register(Check("trust_entity_incomplete", "medium", "بيانات الكيان ناقصة",
               "Entity markup is incomplete",
               "الكيان موجود لكن ناقصه خصائص أساسية (الاسم أو الرابط أو العنوان للتجاري)، "
               "والخصائص الناقصة بتقلل فايدة الماركب.",
               "The entity exists but is missing required properties (name, url, or a local business address).",
               "كمّل الخصائص المطلوبة في الماركب: name وurl، وللنشاط المحلي address وtelephone.",
               "Complete the required properties: name and url, plus address and telephone for a local business.", run))

register(Check("trust_entity_off_home", "medium", "بيانات الكيان غير موجودة على الصفحة الرئيسية",
               "Entity markup is not on the home page",
               "الكيان معرّف في صفحة أخرى، لكن الرئيسية هي التي يقرأها جوجل لتحديد صاحب الموقع واسمه.",
               "The entity is declared somewhere else, but the home page is where Google looks for the site's owner and name.",
               "انقل الماركب أو كرّره على الصفحة الرئيسية.",
               "Move or repeat the markup on the home page.", run))

register(Check("trust_entity_thin", "low", "بيانات الكيان لا تتضمن شعارًا ولا حسابات رسمية",
               "Entity markup has no logo or sameAs",
               "الكيان متعرّف بالاسم والرابط بس، من غير لوجو ولا روابط لحساباته الرسمية، "
               "وهذا ما يربط الموقع بالكيان في نتائج البحث واللوحة المعرفية.",
               "The entity has a name and a url but no logo and no sameAs links, which is what ties the site to the entity in Search.",
               "أضف logo وsameAs (حسابات الموقع الرسمية) في ماركب Organization.",
               "Add logo and sameAs (the site's official profiles) to the Organization markup.", run))
register(Check("trust_entity_unknown", "info", "لا يمكن تحديد بيانات الكيان",
               "Cannot determine the entity markup",
               "الزحف صغير جدًا، فلا يمكن الحكم على وجود ماركب كيان في الموقع من عدمه.",
               "The crawl is too small to say whether the site carries entity markup.",
               "اعمل فحص كامل للموقع.", "Run a fuller crawl.", run))


# --------------------------------------------------------------- reputation
# R99: the trust layer has a reputation half. What a single crawl can see is
# whether the site offers any proof at all - a reviews/testimonials/press page,
# or review and rating markup - not whether that proof is good.

def run_reputation(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("trust")
        if not isinstance(sig, dict):
            continue
        if sig.get("reputation_links") or sig.get("schema_reviews"):
            continue
        # A two-page crawl cannot see a reputation page that lives on page
        # nine: that is "cannot tell", and it is reported as such below.
        if len(ctx.ok_pages) < 5:
            continue
        out.append({"check_id": "trust_reputation_missing", "severity": "medium",
                    "page_id": p.id, "details": {"url": p.url}})
    return out


def run_reputation_unknown(ctx):
    out = []
    if len(ctx.ok_pages) >= 5:
        return out
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("trust")
        if not isinstance(sig, dict):
            continue
        if sig.get("reputation_links") or sig.get("schema_reviews"):
            continue
        out.append({"check_id": "trust_reputation_unknown", "severity": "info",
                    "page_id": p.id,
                    "details": {"url": p.url, "pages_crawled": len(ctx.ok_pages),
                                "reason": "crawl_too_small"}})
    return out


register(Check("trust_reputation_missing", "medium",
               "لا يوجد دليل سمعة على الموقع",
               "No reputation evidence on the site",
               "الصفحة غير مربوطة بأي صفحة آراء أو شهادات أو صحافة أو جوائز، ولا يوجد ماركب تقييمات. "
               "طبقة الثقة ليست فقط «من أنت» و«كيف أتواصل معك»، بل تشمل أيضًا «من يثق بك غيرك» — "
               "وهذا ما يفرق في الموضوعات الحساسة (YMYL).",
               "The page links to no reviews, testimonials, press or awards page, and there is no review markup. "
               "The trust layer is not only who you are and how to reach you, it is also who else vouches for you, which is what moves YMYL topics.",
               "أضف صفحة آراء عملاء حقيقية أو شهادات أو تغطية صحافة أو جوائز، واربطها من الموقع، وأضف ماركب تقييمات لو عنده تقييمات فعلية.",
               "Add a real reviews, testimonials, press or awards page, link it from the site, and add rating markup when you have genuine ratings.",
               run_reputation))

register(Check("trust_reputation_unknown", "info",
               "لا يمكن تحديد وجود دليل سمعة",
               "Cannot tell whether reputation evidence exists",
               "الزحف صغير (أقل من 5 صفحات)، فلا يمكن القول بوجود صفحة آراء أو جوائز في مكان آخر في الموقع. "
               "الحالة هذه «لا يمكن التحديد»، وليست نقصًا.",
               "The crawl covered fewer than five pages, so we cannot say whether a reviews or awards page exists elsewhere on the site. "
               "This is \"cannot tell\", not a missing item.",
               "وسّع عدد صفحات الزحف أو أضف صفحة السمعة واربطها من القائمة الرئيسية.",
               "Raise the crawl page limit, or add the reputation page and link it from the main navigation.",
               run_reputation_unknown))
