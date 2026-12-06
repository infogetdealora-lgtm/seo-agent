from app.core.crawler.crawl import _clip


def test_clip_long_url_fits_varchar_1000():
    long = "https://accounts.google.com/v3/signin?" + "x" * 1500
    assert len(_clip(long)) == 1000


def test_clip_keeps_short_and_none():
    assert _clip("https://a.b/c") == "https://a.b/c"
    assert _clip(None) is None


def test_strict_columns_clipped_and_run_finishes_done():
    """Page with over-long lang/canonical/robots_meta/url + Issue.check_id:
    every String attribute must fit its model length after flush, and the
    run must still finalize 'done' (Kareem: the VARCHAR blow-up case)."""
    from sqlalchemy import create_engine, String
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db.models import Base, Project, CrawlRun, Page, Issue, User
    from app.core.crawler.crawl import _finalize_run
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    u = User(email="c@x.test", password_hash="x"); s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    run = CrawlRun(project_id=p.id, status="running"); s.add(run); s.commit()
    long = "x" * 3000
    pg = Page(crawl_run_id=run.id, url="https://a.test/" + long,
              final_url="https://a.test/" + long, canonical="https://a.test/" + long,
              lang=long, robots_meta=long, content_hash=long, status_code=200)
    iss = Issue(crawl_run_id=run.id, check_id=long, severity=long)
    s.add_all([pg, iss]); s.flush()
    for obj in (pg, iss):
        for col in obj.__table__.columns:
            n = getattr(col.type, "length", None)
            v = getattr(obj, col.key)
            if n and isinstance(col.type, String) and isinstance(v, str):
                assert len(v) <= n, col.key
    assert _finalize_run(s, run, "done") is True
    s.refresh(run)
    assert run.status == "done"


def test_excluded_paths():
    from app.core.crawler.extract import is_excluded_path
    for u in ("https://a.test/auth/google", "https://a.test/logout",
              "https://a.test/admin", "https://a.test/admin/users"):
        assert is_excluded_path(u)
    for u in ("https://a.test/author", "https://a.test/en/probe-fixture",
              "https://a.test/"):
        assert not is_excluded_path(u)


def test_crawl_sitemap_filter_wired():
    """Sitemap URLs are filtered before they reach the queue, and so is the
    queue itself. Parent and child sitemaps go through the same reader now, so
    the filter is one line there instead of one per loop."""
    import inspect
    from app.core.crawler import crawl
    assert inspect.getsource(crawl.sitemap_read).count("is_excluded_path(u)") == 1
    assert inspect.getsource(crawl._run_crawl_inner).count("is_excluded_path(") >= 1
