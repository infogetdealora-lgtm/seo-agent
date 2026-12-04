"""Per-platform fix steps shown inside each issue.

Ahmed's requirement: every issue in the report tells the merchant exactly
where to fix it on their platform (Salla, Zid, WordPress, Shopify). Keys are
check_ids; each entry maps a platform slug to ordered steps (AR + EN).
Generic platforms keep the check's own fix text.
"""

# check_id -> platform -> (steps_ar, steps_en)
PLATFORM_FIXES: dict[str, dict[str, tuple[str, str]]] = {
    "title_missing": {
        "salla": ("في لوحة سلة: المنتجات ← اختر المنتج ← حقل «عنوان الصفحة (SEO)». للصفحات التعريفية: الصفحات التعريفية ← تحرير ← إعدادات SEO.",
                  "In Salla: Products → pick the product → “Page title (SEO)” field. For custom pages: Custom Pages → Edit → SEO settings."),
        "zid": ("في لوحة زد: المنتجات ← اختر المنتج ← تبويب «تحسين محركات البحث (SEO)» ← حقل عنوان الصفحة.",
                "In Zid: Products → pick the product → the SEO tab → page title field."),
        "wordpress": ("ركّب إضافة Rank Math أو Yoast، ثم افتح المقال أو الصفحة وستجد حقل «عنوان SEO» أسفل المحرر.",
                      "Install Rank Math or Yoast, open the post or page, and use the “SEO title” field under the editor."),
        "shopify": ("في Shopify: المنتجات ← اختر المنتج ← قسم «معاينة محرك البحث» ← تحرير ← حقل عنوان الصفحة.",
                    "In Shopify: Products → pick the product → “Search engine listing” → Edit → Page title."),
    },
    "title_duplicate": {
        "salla": ("افتح كل منتج أو صفحة مكررة العنوان من قائمة المنتجات وعدّل حقل عنوان SEO ليكون فريدًا (اسم المنتج + ميزته).",
                  "Open each duplicated product/page from the Products list and make its SEO title unique (product name + key attribute)."),
        "zid": ("من قائمة المنتجات، افتح كل منتج وعدّل عنوانه في تبويب SEO بحيث لا يتكرر بين صفحتين.",
                "From the Products list, edit each product's SEO tab title so no two pages share it."),
        "wordpress": ("من قائمة المقالات والصفحات، عدّل عنوان SEO لكل صفحة عبر Rank Math أو Yoast ليكون مختلفًا.",
                      "From the posts/pages list, give each one a distinct SEO title via Rank Math or Yoast."),
        "shopify": ("عدّل «عنوان الصفحة» في قسم معاينة محرك البحث لكل منتج أو صفحة مكررة.",
                    "Edit the “Page title” in each duplicated product's search engine listing."),
    },
    "title_too_long": {
        "salla": ("قصّر عنوان SEO في إعدادات المنتج إلى نحو 50-60 حرفًا، مع أهم كلمة في البداية.",
                  "Shorten the product's SEO title to about 50-60 characters, main keyword first."),
        "zid": ("قصّر عنوان الصفحة في تبويب SEO للمنتج إلى نحو 50-60 حرفًا.",
                "Shorten the page title in the product's SEO tab to about 50-60 characters."),
        "wordpress": ("عدّل عنوان SEO في Rank Math أو Yoast واتبع مؤشر الطول حتى يتحول للأخضر.",
                      "Edit the SEO title in Rank Math or Yoast until its length indicator turns green."),
        "shopify": ("قصّر «عنوان الصفحة» في معاينة محرك البحث إلى 50-60 حرفًا.",
                    "Shorten the “Page title” in the search engine listing to 50-60 characters."),
    },
    "title_too_short": {
        "salla": ("وسّع عنوان SEO بكلمات وصفية: نوع المنتج + أهم ميزة + المناسبة.",
                  "Expand the SEO title with descriptive words: product type + key feature + occasion."),
        "zid": ("وسّع عنوان الصفحة في تبويب SEO بكلمات يبحث عنها العميل.",
                "Expand the SEO tab title with words customers actually search for."),
        "wordpress": ("وسّع عنوان SEO في الإضافة بكلمات وصفية مستهدفة.",
                      "Expand the SEO title in your plugin with descriptive target words."),
        "shopify": ("وسّع «عنوان الصفحة» بكلمات وصفية عن المنتج.",
                    "Expand the “Page title” with descriptive product words."),
    },
    "meta_missing": {
        "salla": ("في لوحة سلة: المنتجات ← اختر المنتج ← حقل «وصف الصفحة (SEO)». اكتب 140-160 حرفًا تلخص العرض مع دعوة للنقر.",
                  "In Salla: Products → pick the product → “Page description (SEO)”. Write 140-160 chars summarizing the offer with a reason to click."),
        "zid": ("في تبويب SEO للمنتج، املأ حقل «وصف الصفحة» بجملة تسويقية من 140-160 حرفًا.",
                "In the product's SEO tab, fill the page description with a 140-160 char marketing sentence."),
        "wordpress": ("في Rank Math أو Yoast أسفل المحرر، املأ حقل «الوصف» (Meta Description).",
                      "In Rank Math or Yoast below the editor, fill the meta description field."),
        "shopify": ("في قسم معاينة محرك البحث للمنتج، املأ حقل «الوصف».",
                    "In the product's search engine listing, fill the “Description” field."),
    },
    "meta_duplicate": {
        "salla": ("عدّل وصف SEO لكل منتج مكرر ليصف منتجه تحديدًا (اللون، المقاس، الخامة).",
                  "Edit each duplicated product's SEO description to describe that specific item (color, size, material)."),
        "zid": ("اكتب وصفًا فريدًا لكل منتج في تبويب SEO بدل الوصف المكرر.",
                "Write a unique description per product in its SEO tab."),
        "wordpress": ("عدّل وصف الميتا لكل صفحة عبر الإضافة ليكون مختلفًا.",
                      "Give each page a distinct meta description via your SEO plugin."),
        "shopify": ("عدّل وصف كل منتج في معاينة محرك البحث ليختلف عن باقي المنتجات.",
                    "Edit each product's search listing description so it differs from the rest."),
    },
    "meta_too_long": {
        "salla": ("قصّر وصف SEO إلى 140-160 حرفًا في إعدادات المنتج.",
                  "Trim the SEO description to 140-160 characters in the product settings."),
        "zid": ("قصّر وصف الصفحة في تبويب SEO إلى 160 حرفًا أو أقل.",
                "Trim the page description in the SEO tab to 160 characters or fewer."),
        "wordpress": ("اتبع مؤشر الطول في Rank Math أو Yoast حتى يصبح الوصف ضمن الحد.",
                      "Follow the length indicator in Rank Math or Yoast until the description is within range."),
        "shopify": ("قصّر حقل الوصف في معاينة محرك البحث إلى 160 حرفًا أو أقل.",
                    "Trim the listing description to 160 characters or fewer."),
    },
    "meta_too_short": {
        "salla": ("وسّع وصف SEO إلى 140 حرفًا على الأقل مع أهم كلمات المنتج.",
                  "Expand the SEO description to at least 140 characters with the product's key terms."),
        "zid": ("وسّع وصف الصفحة في تبويب SEO بمزايا المنتج ودعوة للشراء.",
                "Expand the SEO tab description with benefits and a call to buy."),
        "wordpress": ("وسّع وصف الميتا في الإضافة بمزايا وكلمات مستهدفة.",
                      "Expand the meta description in your plugin with benefits and target words."),
        "shopify": ("وسّع الوصف في معاينة محرك البحث بمزايا المنتج.",
                    "Expand the listing description with the product's benefits."),
    },
    "canonical_missing": {
        "salla": ("سلة يضيف canonical تلقائيًا للمنتجات؛ للصفحات المخصصة راجع مصمم الثيم أو فريق سلة إن ظهرت الصفحة بدونه.",
                  "Salla adds canonicals automatically for products; for custom pages ask your theme developer or Salla support if one is missing."),
        "zid": ("زد يضيف canonical تلقائيًا؛ إن ظهرت صفحة بدونه راجع الدعم الفني لزد أو إعدادات الثيم.",
                "Zid adds canonicals automatically; if a page lacks one, contact Zid support or check theme settings."),
        "wordpress": ("إضافة Rank Math أو Yoast تضبط canonical تلقائيًا؛ تأكد من تفعيل الإضافة وعدم تعارض إضافتين للسيو.",
                      "Rank Math or Yoast set canonicals automatically; make sure one SEO plugin is active and no two plugins conflict."),
        "shopify": ("Shopify يضيف canonical تلقائيًا؛ إن فقد راجع ملفات الثيم (theme.liquid) أو مطور الثيم.",
                    "Shopify adds canonicals automatically; if missing, check theme.liquid or ask your theme developer."),
    },
    "canonical_conflict": {
        "salla": ("تأكد أن رابط المنتج في إعداداته هو الرابط الأساسي نفسه، وأن الثيم لا يحقن canonical يدويًا.",
                  "Make sure the product URL is the primary one and the theme does not inject a manual canonical."),
        "zid": ("راجع إعدادات الثيم أو التطبيقات المثبتة التي قد تضيف canonical مختلفًا.",
                "Check theme settings or installed apps that may inject a different canonical."),
        "wordpress": ("تأكد أن إضافة سيو واحدة فقط تضبط canonical، وأن «عنوان الموقع» في الإعدادات العامة صحيح.",
                      "Ensure a single SEO plugin sets canonicals and that Settings → Site Address is correct."),
        "shopify": ("راجع theme.liquid وأي تطبيق SEO مثبت يعدّل canonical.",
                    "Review theme.liquid and any installed SEO app that edits canonicals."),
    },
    "images_without_alt": {
        "salla": ("في تعديل المنتج، مرر على كل صورة وأضف «النص البديل» واصفًا الصورة بالعربية.",
                  "While editing a product, open each image and add Arabic alt text describing it."),
        "zid": ("في صور المنتج، اضغط على كل صورة واملأ حقل النص البديل.",
                "In the product images, click each one and fill the alt text field."),
        "wordpress": ("من مكتبة الوسائط أو داخل المقال، اضغط كل صورة واملأ حقل «النص البديل».",
                      "From the media library or inside the post, click each image and fill the alt text field."),
        "shopify": ("في صور المنتج اضغط «ALT» على كل صورة وأضف وصفًا قصيرًا.",
                    "In product images click “ALT” on each image and add a short description."),
    },
    "thin_page": {
        "salla": ("أضف وصفًا تفصيليًا للمنتج (الخامة، المقاسات، طريقة الاستخدام) من تعديل المنتج ← حقل الوصف.",
                  "Add a detailed product description (material, sizes, usage) from product edit → description field."),
        "zid": ("وسّع وصف المنتج من تعديل المنتج بمحتوى مفيد لا يقل عن 300 كلمة للصفحات المهمة.",
                "Expand the product description with useful content, 300+ words for key pages."),
        "wordpress": ("وسّع محتوى الصفحة أو المقال بمعلومات حقيقية تفيد الزائر (300+ كلمة للصفحات المهمة).",
                      "Expand the page or post with genuinely useful content (300+ words for key pages)."),
        "shopify": ("وسّع وصف المنتج من صفحة تعديل المنتج، وأضف أسئلة شائعة إن أمكن.",
                    "Expand the product description and consider adding an FAQ section."),
    },
    "schema_invalid": {
        "salla": ("الثيمات الرسمية تضيف بيانات المنتج المنظمة تلقائيًا؛ إن ظهر خطأ راجع متجر الثيمات أو الدعم.",
                  "Official themes add product structured data automatically; if invalid, contact the theme store or support."),
        "zid": ("راجع التطبيقات المثبتة التي تضيف بيانات منظمة، أو دعم زد الفني.",
                "Review installed apps that add structured data, or Zid support."),
        "wordpress": ("استخدم إضافة Rank Math أو Yoast لتوليد Schema صحيح بدل الكود اليدوي.",
                      "Use Rank Math or Yoast to generate valid schema instead of hand-written code."),
        "shopify": ("راجع تطبيق SEO المثبت أو ملفات الثيم التي تضيف JSON-LD.",
                    "Check your installed SEO app or theme files that inject JSON-LD."),
    },
    "mixed_content": {
        "salla": ("استبدل أي صورة أو ملف يُحمَّل عبر http:// بنسخة https:// في وصف المنتج أو الثيم.",
                  "Replace any http:// image or file with its https:// version in the product description or theme."),
        "zid": ("حدّث روابط الصور والملفات في الوصف والثيم إلى https.",
                "Update image and file URLs in descriptions and the theme to https."),
        "wordpress": ("استخدم إضافة Really Simple SSL لتحويل كل الموارد الداخلية إلى https.",
                      "Use the Really Simple SSL plugin to switch all internal resources to https."),
        "shopify": ("حدّث روابط الصور في الوصف والثيم إلى https أو إلى روابط CDN الخاصة بـ Shopify.",
                    "Update image URLs in descriptions and theme to https or Shopify CDN URLs."),
    },
    "slow_page": {
        "salla": ("اضغط صور المنتجات قبل رفعها (webp)، وقلل التطبيقات غير الضرورية من متجر التطبيقات.",
                  "Compress product images before upload (webp), and remove unneeded apps from the app store."),
        "zid": ("اضغط الصور وقلل التطبيقات المثبتة، وراجع سرعة الثيم المستخدم.",
                "Compress images, reduce installed apps, and review your theme's speed."),
        "wordpress": ("ركّب إضافة كاش (WP Super Cache مجانًا) واضغط الصور (Smush مجانًا).",
                      "Install a cache plugin (WP Super Cache, free) and compress images (Smush, free)."),
        "shopify": ("اضغط الصور وقلل التطبيقات المثبتة، واستخدم ثيمًا سريعًا محدثًا.",
                    "Compress images, reduce installed apps, and use an updated fast theme."),
    },
}


def platform_fix(check_id: str, platform: str, lang: str) -> str:
    """Steps for this check on this platform, or '' when none is recorded."""
    entry = PLATFORM_FIXES.get(check_id, {})
    pair = entry.get(platform)
    if not pair and platform == "woocommerce":
        pair = entry.get("wordpress")
    if not pair:
        return ""
    return pair[0] if lang == "ar" else pair[1]


PLATFORM_NAMES = {
    "salla": ("سلة", "Salla"), "zid": ("زد", "Zid"),
    "wordpress": ("ووردبريس", "WordPress"),
    "woocommerce": ("ووردبريس (ووكومرس)", "WordPress (WooCommerce)"),
    "shopify": ("شوبيفاي", "Shopify"),
    "generic": ("منصة مخصّصة", "Custom platform"),
    "auto": ("اكتشاف تلقائي", "Auto detect"),
}
_FALLBACK = ("منصة مخصّصة", "Custom platform")


def platform_label(platform: str, lang: str) -> str:
    """Human label for a platform slug. Never returns the raw slug: an
    unknown value would leak English internals into the Arabic report."""
    pair = PLATFORM_NAMES.get((platform or "").lower(), _FALLBACK)
    return pair[0] if lang == "ar" else pair[1]
