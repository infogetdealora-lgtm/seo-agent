"""English plural for one page: no "1 pages" in reports and counters (UX item 8)."""
import json, pathlib


def test_singular_keys_exist_in_both_languages():
    base = pathlib.Path(__file__).resolve().parents[1] / "app" / "locales"
    for lang in ("ar", "en"):
        d = json.loads((base / f"{lang}.json").read_text(encoding="utf8"))
        for k in ("dash.pages_scanned_one", "issues.group.more_one", "client.ev.crawl_done_one"):
            assert d.get(k), (lang, k)


def test_report_templates_pluralise_english():
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "core" / "reports" / "templates"
    client = (root / "client_report.html").read_text(encoding="utf8")
    assert "'page' if pages_count == 1" in client
    assert "'page' if it.count == 1" in client
    full = (root / "report.html").read_text(encoding="utf8")
    assert "'page' if s.rows|length == 1" in full


def test_report_has_back_to_project_link():
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "core" / "reports" / "templates"
    full = (root / "report.html").read_text(encoding="utf8")
    assert 'href="/projects/{{ project.id }}"' in full
    assert "رجوع للمشروع" in full and "Back to project" in full


def test_landing_has_no_theme_toggle():
    """One light palette only (Ahmed's design, 2026-12-05): the dark/light toggle
    and its localStorage hook are gone from the landing and the app shell."""
    base = pathlib.Path(__file__).resolve().parents[1] / "app" / "web"
    land = (base / "templates" / "landing.html").read_text(encoding="utf8")
    base_tpl = (base / "templates" / "base.html").read_text(encoding="utf8")
    assert "theme-toggle" not in land and "z-theme" not in land
    assert "theme-toggle" not in base_tpl and "z-theme" not in base_tpl


def test_schema_type_options_are_localised_with_technical_values():
    base = pathlib.Path(__file__).resolve().parents[1]
    tpl = (base / "app" / "web" / "templates" / "schema.html").read_text(encoding="utf8")
    assert "t('schema.t.' + ty)" in tpl
    ar = json.loads((base / "app" / "locales" / "ar.json").read_text(encoding="utf8"))
    for ty in ("Organization", "Article", "FAQPage", "HowTo", "Product"):
        assert f"({ty})" in ar[f"schema.t.{ty}"]


def test_schema_copy_button_sits_above_the_code():
    tpl = (pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "schema.html").read_text(encoding="utf8")
    assert tpl.index("navigator.clipboard") < tpl.index('<pre id="zsc-out"')


def test_robots_page_has_download_and_live_check():
    base = pathlib.Path(__file__).resolve().parents[1]
    tpl = (base / "app" / "web" / "templates" / "robots_ai.html").read_text(encoding="utf8")
    assert "robots.download" in tpl and "robots.check_live" in tpl and "/robots.txt" in tpl


def test_pretty_json_keeps_arabic_readable():
    from app.main import templates
    out = templates.env.from_string("{{ v | pretty_json }}").render(v={"name": "ظهور"})
    assert "ظهور" in out and "\\u0638" not in out


def test_validation_messages_are_localised_in_app_js():
    js = (pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "app.js").read_text(encoding="utf8")
    assert "اكتب بريدًا إلكترونيًا صحيحًا" in js and "Enter a valid email address" in js
    assert 'addEventListener("invalid"' in js


def test_login_error_links_to_the_code_form():
    tpl = (pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "login.html").read_text(encoding="utf8")
    assert 'href="#code-form"' in tpl and 'id="code-form"' in tpl
