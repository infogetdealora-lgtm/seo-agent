from app.i18n import catalog, t, is_rtl


def test_catalogs_in_sync():
    assert set(catalog("ar")) == set(catalog("en"))


def test_defaults_and_rtl():
    assert t("app.name") == "SEO Agent"
    assert is_rtl("ar") and not is_rtl("en")
    assert t("projects.empty", "en").startswith("No projects")
