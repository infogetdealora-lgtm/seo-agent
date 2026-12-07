"""AEO/GEO readiness score (GEO plan, item 3).

Turns one page's HTML plus the crawler-access facts into a 0-100 score and a
list of fixes an owner can act on. The five categories are the ones that
actually move a site from "indexable" to "quotable": can the answer engines
reach it, do they get a map (llms.txt), is the page shaped as an answer, is
the entity declared in structured data, and are the trust signals there.

Pure: takes HTML text and the dict from crawlers.audit_access, returns data.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser

# Weights, grounded in the knowledge base (docs/knowledge-base/rules.json).
# llms.txt sits at 5, not 15: Google says outright that no new machine-readable
# file is needed to appear in AI features (appearance/ai-features, R34), and the
# file itself is a community proposal, not a standard (llmstxt.org, R36). The
# points moved to the two things the citation research does support: a page
# shaped as an answer (GEO, KDD 2024, R37) and the trust signals around it
# (Rater Guidelines, R22/R41).
WEIGHTS = [
    ("access", 25),
    ("llms", 5),
    ("structure", 30),
    ("schema", 20),
    ("trust", 20),
]

# Shown as experimental in the report: scored, but not sold as a ranking input.
EXPERIMENTAL = {"llms"}

LABELS = {
    "access": "وصول زواحف الإجابات",
    "llms": "ملف llms.txt (تجريبي)",
    "structure": "بنية الصفحة كإجابة",
    "schema": "السكيما والكيان",
    "trust": "إشارات الثقة",
}

_SPACES = re.compile(r"\s+")
_QUESTION = re.compile(r"[?؟]\s*$")
# Tags that end the text we were capturing; inline tags (a, img, span, b)
# must not, or one sentence split by a link would become two paragraphs.
_BOUNDARY = {"title", "h1", "h2", "h3", "p", "div", "li", "td", "section",
             "article", "header", "footer", "nav", "ul", "ol", "br", "script",
             "style", "noscript", "table", "tr", "blockquote"}


class _Extract(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self.metas = {}
        self.canonical = ""
        self.hreflang = []
        self.headings = []          # (level, text)
        self.images = []            # alt or None
        self.paragraphs = []        # text
        self.links = []             # (href, rel)
        self.jsonld = []            # raw strings
        self.time_datetimes = []
        self._stack = []
        self._buf = []
        self._in = ""
        self._skip = 0
        self._script_type = ""

    def _flush(self):
        """Close whatever text we were capturing (handles unclosed tags)."""
        tag, text = self._in, _SPACES.sub(" ", "".join(self._buf)).strip()
        self._in, self._buf = "", []
        if tag == "title":
            self.title = text
        elif tag in ("h1", "h2", "h3"):
            if text:
                self.headings.append((int(tag[1]), text))
        elif tag == "p" and text:
            self.paragraphs.append(text)
        elif tag == "jsonld" and text:
            self.jsonld.append(text)

    def close(self):
        """An unclosed <script> at end of file must still count.

        The stdlib parser holds script bodies back until </script>, so a
        truncated page would otherwise lose the whole JSON-LD block.
        """
        if self._in == "jsonld" and not self._buf:
            self._buf.append(self.rawdata or "")
        self._flush()
        super().close()

    def handle_starttag(self, tag, attrs):
        if self._in and self._in != "jsonld" and tag in _BOUNDARY:
            self._flush()
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self._in = "title"
            self._buf = []
        elif tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            if name:
                self.metas[name] = a.get("content", "")
        elif tag == "link":
            rel = (a.get("rel") or "").lower()
            if "canonical" in rel:
                self.canonical = a.get("href", "")
            if "alternate" in rel and a.get("hreflang"):
                self.hreflang.append(a["hreflang"])
        elif tag in ("h1", "h2", "h3"):
            self._in = tag
            self._buf = []
        elif tag == "p":
            self._in = "p"
            self._buf = []
        elif tag == "a":
            self.links.append((a.get("href", ""), (a.get("rel") or "").lower()))
        elif tag == "img":
            self.images.append(a.get("alt"))
        elif tag == "time":
            if a.get("datetime"):
                self.time_datetimes.append(a["datetime"])
        elif tag == "script":
            self._script_type = (a.get("type") or "").lower()
            if "ld+json" in self._script_type:
                self._in = "jsonld"
                self._buf = []
            else:
                self._skip += 1
        elif tag in ("style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag == "script":
            if self._in == "jsonld":
                self.jsonld.append("".join(self._buf).strip())
                self._in, self._buf = "", []
            else:
                self._skip = max(0, self._skip - 1)
        elif tag == self._in:
            self._flush()

    def handle_data(self, data):
        if self._in and not self._skip:
            self._buf.append(data)


def extract(html: str) -> dict:
    p = _Extract()
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001 - malformed markup must not break a scan
        pass
    types, same_as, dates = [], [], []
    for raw in p.jsonld:
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        for node in (data if isinstance(data, list) else [data]):
            for item in (node.get("@graph") if isinstance(node, dict) else None) or [node]:
                if not isinstance(item, dict):
                    continue
                t = item.get("@type")
                if isinstance(t, str):
                    types.append(t)
                elif isinstance(t, list):
                    types.extend(str(x) for x in t)
                if item.get("sameAs"):
                    same_as.extend(item["sameAs"] if isinstance(item["sameAs"], list)
                                   else [item["sameAs"]])
                for key in ("dateModified", "datePublished"):
                    if item.get(key):
                        dates.append(str(item[key]))
    words = sum(len(x.split()) for x in p.paragraphs)
    return {
        "lang": p.lang,
        "title": p.title,
        "meta_description": p.metas.get("description", ""),
        "robots_meta": p.metas.get("robots", ""),
        "og_title": p.metas.get("og:title", ""),
        "canonical": p.canonical,
        "hreflang": p.hreflang,
        "headings": p.headings,
        "h1": [t for lvl, t in p.headings if lvl == 1],
        "question_headings": [t for _, t in p.headings if _QUESTION.search(t)],
        "images": len(p.images),
        "images_no_alt": sum(1 for a in p.images if a is not None and not a.strip()),
        "paragraphs": p.paragraphs,
        "words": words,
        "jsonld_blocks": len(p.jsonld),
        "types": sorted(set(types)),
        "same_as": same_as,
        "dates": dates,
        "links": p.links,
        "time_datetimes": p.time_datetimes,
    }


def _answer_paragraph(paragraphs) -> str:
    """The first short paragraph that reads like a direct answer."""
    for text in paragraphs[:6]:
        n = len(text.split())
        if 20 <= n <= 90:
            return text
    return ""


def _pct(have: float, need: float) -> int:
    if need <= 0:
        return 100
    return max(0, min(100, int(round(100 * have / need))))


def score(access: dict, page: dict) -> dict:
    """Five category scores, a weighted total, and the fixes that raise it."""
    issues = []

    def issue(check_id, severity, title, fix, category):
        issues.append({"check_id": check_id, "severity": severity,
                       "title": title, "fix": fix, "category": category})

    # 1) can the answer engines reach the site
    bots = access.get("bots") or []
    cite = [b for b in bots if b["kind"] == "citation"]
    blocked_cite = [b for b in cite if b["state"] == "blocked"]
    partial_cite = [b for b in cite if b["state"] == "partial"]
    access_score = 100
    if access.get("robots", {}).get("blanket_block"):
        access_score = 0
        issue("aeo_robots_blanket", "high",
              "robots.txt بيقفل الموقع على كل الزواحف",
              "شيل «User-agent: * / Disallow: /» أو استثني زواحف الإجابات صراحة.",
              "access")
    elif blocked_cite:
        access_score = max(0, 100 - 12 * len(blocked_cite))
        names = "، ".join(b["agent"] for b in blocked_cite)
        issue("aeo_bots_blocked", "high",
              f"زواحف إجابات مقفولة في robots.txt: {names}",
              f"افتح {names} في robots.txt — هذه هي التي تقتبس الموقع في إجابات AI.",
              "access")
    if partial_cite:
        access_score = max(0, access_score - 4 * len(partial_cite))
        names = "، ".join(b["agent"] for b in partial_cite)
        issue("aeo_bots_partial", "mid",
              f"زواحف مقفولة جزئيًا: {names}",
              "راجع قواعد robots للمسارات المقفولة، وسيب صفحات المحتوى مفتوحة.",
              "access")
    blocked_train = [b for b in bots if b["kind"] == "training" and b["state"] == "blocked"]
    if blocked_train:
        access_score = max(0, access_score - 3 * len(blocked_train))
        issue("aeo_training_bots_blocked", "low",
              "زواحف تدريب مقفولة: " + "، ".join(b["agent"] for b in blocked_train),
              "إغلاقها لا يضر الاقتباس، لكنه يمنع النماذج من معرفة البراند. راجعها إن لم تكن مقصودة.",
              "access")
    if not access.get("robots", {}).get("blanket_block"):
        # The search crawler first: if Googlebot cannot read the page, every
        # other number here is decoration (knowledge base R02).
        search = [b for b in bots if b["kind"] == "search"]
        blocked_search = [b for b in search if b["state"] == "blocked"]
        partial_search = [b for b in search if b["state"] == "partial"]
        if blocked_search:
            access_score = 0
            issue("aeo_googlebot_blocked", "high",
                  "Googlebot مقفول في robots.txt",
                  "افتح Googlebot فورًا: بدونه لا يظهر الموقع في بحث جوجل أصلًا، "
                  "وكل درجة على هذه الشاشة تصبح بلا معنى.",
                  "access")
        elif partial_search:
            access_score = max(0, access_score - 20)
            names = "، ".join(b["agent"] for b in partial_search)
            issue("aeo_googlebot_partial", "high",
                  f"Googlebot مقفول جزئيًا: {names}",
                  "راجع المسارات المقفولة على Googlebot — صفحة محتوى مقفولة لن تُفهرس.",
                  "access")
    if access.get("home_noindex"):
        access_score = 0
        issue("aeo_home_noindex", "high",
              "الصفحة الرئيسية تحمل noindex",
              "أزل noindex من الميتا تاج — فبدونها لا توجد فهرسة أصلًا.",
              "access")
    if not access.get("robots", {}).get("sitemaps"):
        access_score = max(0, access_score - 15)
        issue("aeo_no_sitemap", "mid",
              "لا توجد خريطة موقع معلنة",
              "أضف «Sitemap: https://الموقع/sitemap.xml» في robots.txt.",
              "access")
    if access.get("home", {}).get("status") not in (200, 301, 302):
        access_score = min(access_score, 20)
        issue("aeo_home_status", "high",
              "الصفحة الرئيسية لا تُرجع 200",
              "اتأكد إن الموقع بيفتح من غير تسجيل دخول أو حماية.",
              "access")

    # 2) the map an assistant reads first
    llms = access.get("llms") or {}
    llms_score = 0
    if llms.get("present"):
        llms_score = 60
        if llms.get("h1"):
            llms_score += 10
        if llms.get("summary"):
            llms_score += 10
        if (llms.get("links") or 0) >= 5:
            llms_score += 20
        elif (llms.get("links") or 0) >= 1:
            llms_score += 10
        if not llms.get("summary"):
            issue("aeo_llms_no_summary", "mid",
                  "llms.txt من غير سطر وصف",
                  "أضف بعد العنوان سطر «> وصف الموقع في جملة واحدة».",
                  "llms")
        if (llms.get("links") or 0) < 5:
            issue("aeo_llms_few_links", "mid",
                  "llms.txt يحتوي أقل من 5 روابط",
                  "زوّد صفحات المحتوى المهمة بوصف سطر لكل واحدة.",
                  "llms")
        if (llms.get("bytes") or 0) > 50_000:
            llms_score = min(llms_score, 70)
            issue("aeo_llms_too_big", "mid",
                  f"llms.txt كبير جدًا ({llms['bytes'] // 1024} كيلوبايت)",
                  "الملف المفروض يكون خريطة مختصرة: أقل من 200 رابط وأقل من 50 كيلوبايت.",
                  "llms")
    else:
        issue("aeo_llms_missing", "mid",
              "لا يوجد llms.txt على الموقع (اختياري وتجريبي)",
              "ظهور يولّد الملف من الفحص إن أردت تجربته. جوجل لا تطلبه للظهور في "
              "AI Overviews، فهو إضافة استباقية وليس شرط ترتيب.",
              "llms")

    # 3) is the page shaped like an answer
    structure = 0
    if len(page["h1"]) == 1:
        structure += 20
    elif len(page["h1"]) > 1:
        issue("aeo_multi_h1", "low", "أكثر من H1 في الصفحة",
              "خلّي H1 واحد يعبّر عن الموضوع، والباقي H2.", "structure")
    else:
        issue("aeo_no_h1", "mid", "الصفحة من غير H1",
              "أضف H1 واضحًا يتضمن الموضوع الأساسي.", "structure")
    answer = _answer_paragraph(page["paragraphs"])
    if answer:
        structure += 25
    else:
        issue("aeo_no_answer_paragraph", "high",
              "لا توجد فقرة إجابة مباشرة في أول الصفحة",
              "اكتب فقرة 40-60 كلمة تجاوب سؤال الصفحة في أول 150 كلمة.",
              "structure")
    if page["question_headings"]:
        structure += 20
    else:
        issue("aeo_no_question_headings", "mid",
              "لا توجد عناوين على شكل سؤال",
              "حوّل بعض العناوين لأسئلة يفهمها المستخدم ويسألها للـAI.",
              "structure")
    structure += _pct(min(page["words"], 600), 600) * 20 // 100
    if page["words"] < 300:
        issue("aeo_thin_content", "high",
              "محتوى الصفحة قليل (أقل من 300 كلمة)",
              "الصفحة التي لا تحتوي محتوى كافيًا لا تُقتبس. وسّعها أو اجمعها مع صفحة أم.",
              "structure")
    title = page["title"] or ""
    structure += 10 if 20 <= len(title) <= 70 else 0
    if not title:
        issue("aeo_no_title", "high", "الصفحة من غير title",
              "أضف title يتضمن الموضوع + اسم المتجر.", "structure")
    desc = page["meta_description"] or ""
    structure += 5 if 60 <= len(desc) <= 170 else 0
    if not desc:
        issue("aeo_no_meta_description", "mid", "الصفحة من غير meta description",
              "أضف وصف 120-155 حرف يلخّص الصفحة كإجابة.", "structure")
    structure = min(100, structure)

    # 4) is the entity declared
    types = page["types"]
    schema = 0
    if page["jsonld_blocks"]:
        schema = 25
    else:
        issue("aeo_no_jsonld", "high", "لا يوجد JSON-LD في الصفحة",
              "أضف Organization + WebSite على الرئيسية، والنوع المناسب لكل صفحة.",
              "schema")
    if any(t in types for t in ("Organization", "LocalBusiness", "Store", "OnlineStore")):
        schema += 25
    else:
        issue("aeo_no_org_schema", "mid", "لا توجد سكيما Organization/Store",
              "عرّف الكيان: الاسم، اللوجو، روابط التواصل في sameAs.", "schema")
    if "BreadcrumbList" in types:
        schema += 15
    else:
        issue("aeo_no_breadcrumb", "low", "لا يوجد BreadcrumbList",
              "أضف سكيما المسار — بتوضّح للـAI مكان الصفحة في الموقع.", "schema")
    if any(t in types for t in ("FAQPage", "QAPage", "HowTo")):
        schema += 20
    else:
        issue("aeo_no_faq_schema", "mid", "لا توجد سكيما FAQ/Q&A",
              "حوّل الأسئلة الشائعة إلى سكيما FAQPage — وهي أكثر ما يُقتبس.",
              "schema")
    if any(t in types for t in ("Product", "Offer", "AggregateRating", "Service")):
        schema += 15
    schema = min(100, schema)

    # 5) trust
    trust = 0
    if page["same_as"]:
        trust += 25
    else:
        issue("aeo_no_sameas", "low", "لا يوجد sameAs في السكيما",
              "اربط حسابات المتجر الرسمية في sameAs.", "trust")
    if page["dates"] or page["time_datetimes"]:
        trust += 20
    else:
        issue("aeo_no_dates", "mid", "لا يوجد تاريخ تحديث ظاهر",
              "أضف dateModified في السكيما وتاريخ ظاهر للمقال.", "trust")
    host = access.get("host") or ""
    external = [h for h, rel in page["links"]
                if h.startswith("http") and host and host not in h
                and "nofollow" not in rel]
    if external:
        trust += 20
    else:
        issue("aeo_no_external_links", "low", "لا توجد مصادر خارجية",
              "اذكر مصدر أو اتنين موثوقين — الاقتباس بيتبع المصادر.", "trust")
    low = (page["title"] + " " + page["meta_description"]).lower()
    if any(w in low for w in ("اتصل", "من نحن", "contact", "about", "سياسة")):
        trust += 15
    internal = [h for h, _ in page["links"] if h.startswith("/")]
    if len(internal) >= 10:
        trust += 20
    else:
        issue("aeo_few_internal_links", "low", "روابط داخلية قليلة",
              "اربط الصفحة بصفحات محتوى قريبة منها.", "trust")
    trust = min(100, trust)

    subs = {"access": max(0, min(100, access_score)), "llms": llms_score,
            "structure": structure, "schema": schema, "trust": trust}
    total = sum(subs[k] * w for k, w in WEIGHTS) // 100
    grade = ("ممتاز" if total >= 85 else "جيد" if total >= 70 else
             "مقبول" if total >= 50 else "ضعيف")
    order = {"high": 0, "mid": 1, "low": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    return {
        "score": total,
        "grade": grade,
        "categories": [{"key": k, "label": LABELS[k], "score": subs[k],
                        "weight": w, "experimental": k in EXPERIMENTAL}
                       for k, w in WEIGHTS],
        "issues": issues,
        "answer_paragraph": answer,
    }
