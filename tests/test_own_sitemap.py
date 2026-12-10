"""Our own sitemap lists pages we want indexed, and the doors say noindex.

Measured live 2026-12-10: the sitemap handed Google five URLs, two of them
/login and /signup - 78 and 70 words, nothing to rank. Two of five URLs being
app doors is a third of the site's indexable surface spent on nothing.

The sitemap keeps the pages that are worth a search result and stays honest
about the rest: /login carries noindex, /signup stays reachable by link.
"""
import re

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base
from app.db.session import get_db
from app.main import app


def _client():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)

    def _db():
        db = S()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    return TestClient(app)


def test_the_sitemap_lists_pages_and_not_doors():
    c = _client()
    try:
        r = c.get("/sitemap.xml")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200
    locs = re.findall(r"<loc>([^<]+)</loc>", r.text)
    paths = [re.sub(r"^https?://[^/]+", "", u) or "/" for u in locs]
    assert paths == ["/", "/en", "/privacy"]
    assert "/login" not in paths
    assert "/signup" not in paths


def test_login_is_not_a_search_result():
    c = _client()
    try:
        r = c.get("/login")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200
    assert '<meta name="robots" content="noindex">' in r.text
