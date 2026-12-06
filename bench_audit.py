"""Peak RSS of the real audit path at 250/500/750/1000 pages (item 80)."""
import gc
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.audit import runner
from app.core.audit.base import REGISTRY
from app.core import progress as pg
from app.db.models import Base, CrawlRun, Project

sys.path.insert(0, "/tmp/wt-main")
from bench_pages import seed, rss_mb  # noqa: E402


def main():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    print(f"baseline rss={rss_mb():.1f}MB")
    for n in (250, 500, 750, 1000):
        p = Project(name=f"bench{n}", base_url="https://bench.test")
        db.add(p)
        db.commit()
        run = CrawlRun(project_id=p.id, status="running", pages_count=n)
        db.add(run)
        db.commit()
        seed_rows(db, run.id, n)
        db.expire_all()
        gc.collect()
        before = rss_mb()
        pg.init_run(run.id, [(cid, c.title_ar, c.title_en) for cid, c in REGISTRY.items()])
        s = get_settings().model_copy(update={"visual_audit": False,
                                              "audit_budget_s_manual": 0.001})
        runner.get_settings = lambda: s
        runner.run_audit(db, run, "https://bench.test", mode="manual")
        peak = rss_mb()
        print(f"audit n={n}: rss_before={before:.1f}MB rss_after={peak:.1f}MB "
              f"delta={peak - before:.1f}MB")
        pg.clear_run(run.id)
        db.expire_all()
        gc.collect()


def seed_rows(db, run_id, n):
    import random
    from app.db.models import Page
    rnd = random.Random(11)
    hexes = "0123456789abcdef"
    for i in range(n):
        db.add(Page(crawl_run_id=run_id,
                    url=f"https://bench.test/o/{i}", status_code=200,
                    title=f"عنوان {i}", meta_description="وصف " * 20, h1=f"h1 {i}",
                    canonical=f"https://bench.test/o/{i}", word_count=800,
                    internal_links=[f"https://bench.test/o/{i}-{k}" for k in range(60)],
                    content_hash="".join(rnd.choice(hexes) for _ in range(64)),
                    shingles=["".join(rnd.choice(hexes) for _ in range(16)) for _ in range(64)],
                    extras={"first_paragraph": "نص " * 200, "headings": ["ع " * 10] * 10}))
        if i % 250 == 0:
            db.commit()
    db.commit()


if __name__ == "__main__":
    main()
