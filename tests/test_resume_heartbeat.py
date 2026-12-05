"""Item 70: a resumed run must not carry the heartbeat of the run before it.

The watchdog fails a 'running' row after ~2 minutes of silence. A resume flipped
the old row back to 'running' with its hours-old last_activity_at, so the very
next watchdog tick failed it while the thread was still loading stored pages —
the run then went on behind a "failed" row (Fathi: failed at page 828 after 47s,
resumed at 13:40:14 and failed again while crawling).
"""
import inspect

from app.core.crawler import crawl


def test_resume_refreshes_the_heartbeat_before_loading_pages():
    src = inspect.getsource(crawl._run_crawl_inner)
    i = src.index("if resume_run is not None:")
    j = src.index("else:", i)
    branch = src[i:j]
    assert "last_activity_at" in branch, branch
    # it must land in the same commit that flips the row to 'running', before
    # the page load and the robots/sitemap fetches that take the real time
    assert branch.index("last_activity_at") < branch.index("db.commit()"), branch
