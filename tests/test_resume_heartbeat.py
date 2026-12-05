import inspect
from app.core.crawler import crawl


def test_resume_refreshes_the_heartbeat_before_loading_pages():
    src = inspect.getsource(crawl.run_crawl)
    i = src.index("resume_run is not None")
    j = src.index("db.commit()", i)
    assert "last_activity_at = dt.datetime.utcnow()" in src[i:j]
