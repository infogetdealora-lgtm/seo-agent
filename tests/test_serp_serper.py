"""Serper as a second SERP provider, behind the same interface as SerpApi.

What is tested here is the contract, not the network: the same four names,
the same parsed shape, the same error kinds, and a snapshot that records which
provider produced it. `serpapi.py` is untouched by all of this.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/serp_serper.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402

from app.core.serp import provider, pull, serper, serpapi  # noqa: E402
from app.core.serp.errors import SerpError  # noqa: E402

PAYLOAD = {
    "organic": [
        {"position": 2, "title": "b", "link": "https://www.rival.com/x"},
        {"position": 1, "title": "a", "link": "https://couponatkom.com/y"},
        {"position": 3, "title": "c", "link": "https://other.test/z"},
    ],
    "peopleAlsoAsk": [{"question": "هل كود خصم نمشي شغال؟"}],
    "relatedSearches": [{"query": "كوبون نمشي"}],
}


def test_parse_gives_the_same_shape_as_serpapi():
    got = serper.parse(PAYLOAD, "couponatkom.com")
    assert [r["position"] for r in got["organic"]] == [1, 2, 3]
    assert got["top"]["domain"] == "couponatkom.com"
    assert got["ours"] == 1
    assert got["related"][0] == "هل كود خصم نمشي شغال؟"
    assert got["related"][1] == "كوبون نمشي"
    # the same payload read by the other provider produces the same keys
    assert set(got) == {"organic", "top", "ours", "related"}


def test_parse_ignores_rows_without_a_url_or_position():
    got = serper.parse({"organic": [{"position": 1}, {"link": "https://x.test/a"},
                                    {"position": 0, "link": "https://y.test/b"}]})
    assert got["organic"] == [] and got["top"] is None and got["ours"] is None


def test_provider_registry_returns_the_right_module():
    assert provider.for_type("serper") is serper
    assert provider.for_type("serpapi") is serpapi
    assert provider.for_type("") is serpapi          # unknown reads as the default
    assert provider.for_type("SERPER") is serper     # stored types are lower-case
    assert provider.label("serper") == "Serper"
    assert provider.label("nonsense") == "SerpApi"


def test_a_bad_key_is_an_auth_error(monkeypatch):
    class R:
        status_code = 403
        text = "Unauthorized"

        def json(self):
            return {"message": "Unauthorized"}

    monkeypatch.setattr(serper.httpx, "post", lambda *a, **k: R())
    with pytest.raises(SerpError) as exc:
        serper.fetch("k", "كلمة")
    assert exc.value.kind == "auth"
    assert serper.test_key("k") == (False, "auth")


def test_an_empty_plan_is_a_quota_error(monkeypatch):
    class R:
        status_code = 400
        text = ""

        def json(self):
            return {"message": "Not enough credits"}

    monkeypatch.setattr(serper.httpx, "post", lambda *a, **k: R())
    with pytest.raises(SerpError) as exc:
        serper.fetch("k", "كلمة")
    assert exc.value.kind == "quota"


def test_pull_records_which_provider_answered(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Base, Project, User

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    u = User(email="serper@x.test", password_hash="x")
    db.add(u)
    db.commit()
    p = Project(user_id=u.id, name="p", base_url="https://couponatkom.com")
    db.add(p)
    db.commit()

    monkeypatch.setattr(serper, "fetch", lambda *a, **k: PAYLOAD)
    res = pull.pull_one(db, p.id, "k", "كلمة", our_domain="couponatkom.com",
                        provider="serper")
    assert res["status"] == "pulled"
    assert res["snapshot"].source == "Serper"
    assert len(res["snapshot"].results) == 3
    assert res["snapshot"].our_position == 1


def test_a_serper_failure_does_not_overwrite_a_good_snapshot(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Base, Project, User

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    u = User(email="serper2@x.test", password_hash="x")
    db.add(u)
    db.commit()
    p = Project(user_id=u.id, name="p2", base_url="https://couponatkom.com")
    db.add(p)
    db.commit()

    from app.core import projsettings
    projsettings.set_value(db, p.id, "serp_min_gap_seconds", "0")

    monkeypatch.setattr(serper, "fetch", lambda *a, **k: PAYLOAD)
    good = pull.pull_one(db, p.id, "k", "كلمة", provider="serper")

    def boom(*a, **k):
        raise SerpError("auth", "auth")

    monkeypatch.setattr(serper, "fetch", boom)
    bad = pull.pull_one(db, p.id, "k", "كلمة", provider="serper", force=True)
    assert bad["status"] == "failed" and bad["reason"] == "auth"
    assert good["snapshot"].results == pull.cached(
        db, p.id, "كلمة", "eg", "ar", "desktop", 7).results
