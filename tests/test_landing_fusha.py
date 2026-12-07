"""The landing page speaks simplified MSA, with no Egyptian colloquial left.

The 34-row review from the content agent (2026-12-06) applied to the live page;
the markers below are the colloquial words that review removed. A test, because
the page is edited by several hands and the copy comes back.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "app" / "web" / "templates"

# Egyptian colloquial / foreign words the review removed from the landing page.
MARKERS = [
    "كتير", "مفيش", "بتتكلم", "بيحوّل", "اتبنى", "بيعرف", "لوحده", "ويكتبلك",
    "جوه", "دلوقتي", "ببلاش", "من غير", "بيفحص", "كلّمنا", "وده", "داشبورد",
    "حقيقيتين", "الضغطات", "الصورة الكاملة", "بلا تجميل",
]


def _landing_files():
    files = list(TEMPLATES.glob("landing*.html"))
    files += list((TEMPLATES / "partials").glob("landing_*.html"))
    assert files, "no landing templates found"
    return files


def test_no_colloquial_marker_on_the_landing_page():
    found = {}
    for path in _landing_files():
        text = path.read_text(encoding="utf-8")
        for marker in MARKERS:
            if marker in text:
                found.setdefault(marker, []).append(path.name)
    assert found == {}, f"colloquial markers left: {found}"


def test_the_two_measured_paragraphs_are_short_in_both_languages():
    text = (TEMPLATES / "partials" / "landing_we_scanned.html").read_text(encoding="utf-8")
    block = text.split('class="zs-findings"', 1)[1].split('class="zs-method"', 1)[0]
    rows = re.findall(
        r'<span class="ar">([^<]*)</span><span class="en">([^<]*)</span>', block
    )
    assert len(rows) >= 2, f"the findings rows are missing: {rows}"
    for ar, en in rows:
        assert len(ar) <= 120, (len(ar), ar)
        assert len(en) <= 120, (len(en), en)


def test_feature_46_slogan_sits_above_the_h1_without_replacing_it():
    """Feature 46: Ahmed's slogan «ظهور موقعك في النور» belongs on the hero,
    and the H1 keeps its own two lines."""
    import os
    os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/plan_wa_test.db")
    from fastapi.testclient import TestClient
    from app.main import app
    body = TestClient(app).get("/landing").text
    assert body.count("ظهور موقعك في النور") == 1
    # the slogan is not a heading, and the H1 is untouched
    i = body.index("ظهور موقعك في النور")
    assert "<h1" not in body[max(0, i - 200):i]
    assert "موقعك موجود" in body and "اجعل جوجل يراه" in body
    assert body.count("<h1") == 1
