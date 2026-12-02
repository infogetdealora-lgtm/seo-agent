from types import SimpleNamespace
from app.core.audit.base import Check, Ctx


def test_shared_run_executes_once_per_ctx():
    calls = []

    def run(ctx):
        calls.append(1)
        return [{"check_id": "a"}, {"check_id": "b"}, {"check_id": "b"}]

    mk = lambda cid: Check(cid, "low", "", "", "", "", "", "", run=run)
    ctx = Ctx(pages=[], all_pages=[], base_url="https://x.test", settings=SimpleNamespace())
    got = {c: len(mk(c).issues(ctx)) for c in ("a", "b", "c")}
    assert got == {"a": 1, "b": 2, "c": 0}
    assert len(calls) == 1
    ctx2 = Ctx(pages=[], all_pages=[], base_url="https://x.test", settings=SimpleNamespace())
    mk("a").issues(ctx2)
    assert len(calls) == 2


def test_arabic_links_checks_share_one_run():
    from app.core.audit.base import REGISTRY
    import app.core.audit.checks.arabic_links  # noqa
    ids = ["internal_broken_link", "arabic_link_dead", "arabic_slug_mismatch", "link_unverified"]
    assert len({id(REGISTRY[i].run) for i in ids}) == 1
