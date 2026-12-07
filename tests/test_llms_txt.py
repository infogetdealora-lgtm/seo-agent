"""llms.txt: the generated file, the page that previews it, and the live check.

The builder is pure, so most of this runs without a database. The route
tests use the same sqlite setup as the other page tests.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/llms_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.geo import llms_txt  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


class P:
    def __init__(self, url, title="", desc="", words=500, status=200,
                 robots="", sitemap=True, h=None, final=None):
        self.url = url
        self.final_url = final
        self.title = title
        self.meta_description = desc
        self.word_count = words
        self.status_code = status
        self.robots_meta = robots
        self.from_sitemap = sitemap
        self.content_hash = h


class Proj:
    name = "متجر الاختبار"
    base_url = "https://shop.test"
    description = "متجر إلكتروني للاختبار"


def _pages():
    return [
        P("https://shop.test/", "الرئيسية", "أفضل العروض", 300, h="h-home"),
        P("https://shop.test/blog/post-1", "مقال أول", "شرح الكوبونات", 1200, h="h1"),
        P("https://shop.test/blog/post-2", "مقال تاني", "نصائح الشراء", 900, h="h2"),
        P("https://shop.test/products/abc", "منتج أ", "منتج مميز", 400, h="h3"),
        P("https://shop.test/cart", "السلة", "", 50, h="h4"),
        P("https://shop.test/checkout", "الدفع", "", 20, h="h5"),
        P("https://shop.test/blog/page/2", "صفحة 2", "", 100, h="h6"),
        P("https://shop.test/private", "مخفي", "", 100, robots="noindex,follow", h="h7"),
        P("https://shop.test/broken", "خطأ", "", 0, status=404, h="h8"),
        P("https://other.test/x", "خارجي", "", 100, h="h9"),
        P("https://shop.test/dup", "نسخة مكررة", "", 800, h="h1"),  # same hash as post-1
    ]


def test_file_starts_with_name_and_summary():
    text = llms_txt.build(Proj, _pages(), "ar")
    assert text.startswith("# متجر الاختبار\n")
    assert "> متجر إلكتروني للاختبار" in text
    assert "https://shop.test/blog/post-1" in text


def test_home_comes_first():
    text = llms_txt.build(Proj, _pages(), "ar")
    first_link = next(line for line in text.splitlines() if line.startswith("- ["))
    assert "(https://shop.test)" in first_link


def test_utility_noindex_external_and_error_pages_are_dropped():
    picked = {p["url"] for p in llms_txt.select_pages(_pages(), Proj.base_url)}
    for gone in ("https://shop.test/cart", "https://shop.test/checkout",
                 "https://shop.test/blog/page/2", "https://shop.test/private",
                 "https://shop.test/broken", "https://other.test/x"):
        assert gone not in picked
    assert "https://shop.test/products/abc" in picked


def test_duplicate_content_listed_once():
    urls = [p["url"] for p in llms_txt.select_pages(_pages(), Proj.base_url)]
    assert urls.count("https://shop.test/blog/post-1") == 1
    assert "https://shop.test/dup" not in urls


def test_limit_is_respected():
    pages = [P(f"https://shop.test/p{i}", f"صفحة {i}", "", 100, h=f"x{i}")
             for i in range(30)]
    picked = llms_txt.select_pages(pages, Proj.base_url, limit=10)
    assert len(picked) == 10


def test_sections_use_known_labels():
    text = llms_txt.build(Proj, _pages(), "ar")
    assert "## المدونة" in text
    assert "## المنتجات" in text


def test_english_labels():
    text = llms_txt.build(Proj, _pages(), "en")
    assert "## Blog" in text


def test_no_pages_says_so():
    text = llms_txt.build(Proj, [], "ar")
    assert text.startswith("# متجر الاختبار")
    assert "لا توجد صفحات" in text


def test_descriptions_are_one_line_and_capped():
    long_desc = "كلمة " * 100
    pages = [P("https://shop.test/a", "أ", long_desc, 500)]
    picked = llms_txt.select_pages(pages, Proj.base_url)[0]
    assert "\n" not in picked["desc"]
    assert len(picked["desc"]) <= 161


def test_check_live_present():
    r = llms_txt.check_live("https://shop.test", fetcher=lambda u: (200, "text/plain", "# x\n"))
    assert r["state"] == "present"


def test_check_live_missing_404():
    r = llms_txt.check_live("https://shop.test", fetcher=lambda u: (404, "text/html", "<html>"))
    assert r["state"] == "missing"


def test_check_live_html_200_is_not_published():
    r = llms_txt.check_live("https://shop.test", fetcher=lambda u: (200, "text/html", "<html>"))
    assert r["state"] == "missing"
    assert r["note"] == "html_page"


def test_check_live_server_error():
    r = llms_txt.check_live("https://shop.test", fetcher=lambda u: (500, "text/plain", "boom"))
    assert r["state"] == "error"


def _setup(email="llms-a@zuhoor.dev"):
    from app.db.models import CrawlRun, Page, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-llms", confirmed=True)
    proj = Project(user_id=user.id, name="llms", base_url="https://llms.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    run = CrawlRun(project_id=proj.id, status="done", pages_count=2)
    db.add(run)
    db.commit()
    db.refresh(run)
    db.add_all([
        Page(crawl_run_id=run.id, url="https://llms.test/", status_code=200,
             title="الرئيسية", meta_description="وصف", word_count=300,
             from_sitemap=True, content_hash="a"),
        Page(crawl_run_id=run.id, url="https://llms.test/blog/x", status_code=200,
             title="مقال", meta_description="وصف المقال", word_count=800,
             from_sitemap=True, content_hash="b"),
    ])
    db.commit()
    pid = proj.id
    db.close()
    return email, pid


def test_page_renders_generated_file():
    email, pid = _setup()
    client.post("/login", data={"email": email, "password": "Passw0rd-llms"})
    r = client.get(f"/projects/{pid}/llms")
    assert r.status_code == 200
    assert "llms.txt" in r.text
    assert "https://llms.test/blog/x" in r.text


def test_file_endpoint_is_plain_text():
    email, pid = _setup()
    client.post("/login", data={"email": email, "password": "Passw0rd-llms"})
    r = client.get(f"/projects/{pid}/llms.txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.text.startswith("# llms")
    assert "https://llms.test/" in r.text


def test_file_language_follows_the_project_not_the_ui():
    email, pid = _setup()
    client.post("/login", data={"email": email, "password": "Passw0rd-llms"})
    client.cookies.set("sa_lang", "en")
    r = client.get(f"/projects/{pid}/llms.txt")
    assert "## المدونة" in r.text
    client.cookies.delete("sa_lang")


def test_file_endpoint_requires_login():
    _setup()
    client.cookies.clear()
    r = client.get("/projects/999999/llms.txt", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")
