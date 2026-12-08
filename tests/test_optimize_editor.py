"""Item 58: the Content Optimizer editor saves the owner's own copy as proposals.

It never writes to the site and never generates text: the form starts from the
page's current values and every changed field becomes a proposed change in the
existing approve/apply/verify flow. Content stays behind the advanced gate.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/opt_editor.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_the_editor_form_starts_from_the_current_values():
    html = client.get("/landing").text
    assert "zx.opt" not in html  # the landing never leaks the app keys
    tpl = open("app/web/templates/optimize_zx.html", encoding="utf-8").read()
    assert 'name="title" value="{{ chosen.title' in tpl
    assert 'name="description"' in tpl and 'name="h1"' in tpl
    assert "zx.opt.edit.content_locked" in tpl  # content behind the advanced gate


def test_the_editor_route_proposes_every_changed_field_and_nothing_else():
    src = open("app/web/routes_gsc.py", encoding="utf-8").read()
    assert '@router.post("/projects/{pid}/optimize")' in src
    block = src.split('@router.post("/projects/{pid}/optimize")', 1)[1].split("@router.", 1)[0]
    assert "engine.propose" in block
    assert 'if not new or new == (before or "").strip():' in block  # unchanged fields skipped
    assert "is_advanced(field) and locked" in block  # content gated
    assert "connector" not in block  # the editor itself never writes to the site


def test_the_reason_names_the_editor():
    import json
    ar = json.load(open("app/locales/ar.json", encoding="utf-8"))
    en = json.load(open("app/locales/en.json", encoding="utf-8"))
    assert "zx.opt.edit.reason" in ar and "zx.opt.edit.reason" in en
    for key in ("zx.opt.edit.save", "zx.opt.edit.saved", "zx.opt.edit.locked"):
        assert key in ar and key in en


# ---- functional: the POST really proposes, and only what changed ----------
import pytest  # noqa: E402
from app.web import auth, csrf  # noqa: E402


def _client(user):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    c.cookies.set(csrf.COOKIE, csrf.token_for(user.email))
    return c


@pytest.fixture()
def page_env():
    from app.db.session import SessionLocal
    from app.db.models import User, Project, CrawlRun, Page, Change
    db = SessionLocal()
    u = db.query(User).filter_by(email="opt-editor@zuhoor.dev").first()
    if not u:
        u = auth.create_user(db, "opt-editor@zuhoor.dev", "Passw0rd-x", confirmed=True)
    u.is_active = True
    db.commit()
    p = Project(name="opt-editor", base_url="https://opt-editor.example", user_id=u.id)
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="done")
    db.add(run)
    db.commit()
    pg = Page(crawl_run_id=run.id, url="https://opt-editor.example/a",
              title="قصير", meta_description="", h1="عنوان الصفحة")
    db.add(pg)
    db.commit()
    ids = {"pid": p.id, "uid": u.id, "run": run.id, "url": pg.url}
    db.close()
    yield ids
    db = SessionLocal()
    db.query(Change).filter_by(project_id=ids["pid"]).delete()
    db.query(Page).filter(Page.crawl_run_id == ids["run"]).delete()
    db.query(CrawlRun).filter_by(id=ids["run"]).delete()
    db.query(Project).filter_by(id=ids["pid"]).delete()
    db.query(User).filter_by(id=ids["uid"]).delete()
    db.commit()
    db.close()


def test_posting_the_editor_saves_proposals_for_changed_fields_only(page_env):
    from app.db.session import SessionLocal
    from app.db.models import User, Change
    db = SessionLocal()
    user = db.query(User).filter_by(id=page_env["uid"]).first()
    c = _client(user)
    r = c.post(f"/projects/{page_env['pid']}/optimize",
               data={"url": page_env["url"], "csrf_token": csrf.token_for(user.email),
                     "title": "عنوان أطول شوية للصفحة الجديدة",
                     "description": "وصف ميتا كتبه صاحب الموقع بنفسه للصفحة دي.",
                     "h1": "عنوان الصفحة", "content": ""})
    assert r.status_code == 303
    assert "notice=saved" in r.headers["location"]
    rows = {row.field: row for row in
            db.query(Change).filter_by(project_id=page_env["pid"]).all()}
    assert set(rows) == {"title", "description"}  # h1 unchanged, content empty
    assert rows["title"].before == "قصير"
    assert rows["title"].status == "proposed"
    assert rows["description"].before == ""
    db.close()


def test_the_content_field_is_refused_while_advanced_fields_are_locked(page_env):
    from app.db.session import SessionLocal
    from app.db.models import User, Change
    db = SessionLocal()
    user = db.query(User).filter_by(id=page_env["uid"]).first()
    c = _client(user)
    r = c.post(f"/projects/{page_env['pid']}/optimize",
               data={"url": page_env["url"], "csrf_token": csrf.token_for(user.email),
                     "content": "محتوى جديد للصفحة"})
    assert r.status_code == 303
    assert "locked=1" in r.headers["location"]
    assert db.query(Change).filter_by(project_id=page_env["pid"],
                                      field="content").count() == 0
    db.close()


def test_no_locale_value_carries_a_literal_escape():
    import json
    for loc in ("ar", "en"):
        d = json.load(open(f"app/locales/{loc}.json", encoding="utf-8"))
        offenders = [k for k, v in d.items() if isinstance(v, str) and "\\u" in v]
        assert offenders == []


def test_the_page_list_shows_a_readable_path_not_a_percent_encoded_url():
    import re as _re
    from app.db.session import SessionLocal
    from app.db.models import User, Project, CrawlRun, Page, Change
    db = SessionLocal()
    u = db.query(User).filter_by(email="opt-readable@zuhoor.dev").first()
    if not u:
        u = auth.create_user(db, "opt-readable@zuhoor.dev", "Passw0rd-x", confirmed=True)
    u.is_active = True
    db.commit()
    p = Project(name="opt-readable", base_url="https://opt-readable.example", user_id=u.id)
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="done")
    db.add(run)
    db.commit()
    enc = ("https://opt-readable.example/%d8%b9%d8%b1%d9%88%d8%b6-"
           "%d8%a7%d9%84%d8%ac%d9%85%d8%b9%d8%a9/")
    db.add(Page(crawl_run_id=run.id, url=enc, title="عروض الجمعة", meta_description="",
                h1="عروض", word_count=120))
    db.commit()
    c = _client(u)
    html = c.get(f"/projects/{p.id}/optimize").text
    labels = _re.findall(r"<option value=\"[^\"]*\"[^>]*>([^<]*)</option>", html)
    assert labels, "the page list rendered no options"
    for label in labels:
        assert "%d8" not in label.lower() and "%" not in label
    assert "عروض الجمعة" in html  # the heading is the page title
    db.query(Change).filter_by(project_id=p.id).delete()
    db.query(Page).filter(Page.crawl_run_id == run.id).delete()
    db.query(CrawlRun).filter_by(id=run.id).delete()
    db.query(Project).filter_by(id=p.id).delete()
    db.query(User).filter_by(id=u.id).delete()
    db.commit()
    db.close()
