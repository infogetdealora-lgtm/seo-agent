"""How much RAM does one audit's page load really take? (item 80)

Seeds a crawl run with N realistic Page rows and measures the resident set
before and after the exact query run_audit uses, then after the light-column
version. Numbers, not guesses.
"""
import random
import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker, load_only
from sqlalchemy.pool import StaticPool

from app.db.models import Base, Page, Project, CrawlRun


def rss_mb() -> float:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return 0.0


def seed(db, n: int):
    p = Project(name="bench", base_url="https://bench.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=n)
    db.add(run)
    db.commit()
    rnd = random.Random(7)
    hexes = "0123456789abcdef"
    for i in range(n):
        db.add(Page(
            crawl_run_id=run.id,
            url=f"https://bench.test/offer/{i}-coupon-code-discount",
            final_url=f"https://bench.test/offer/{i}-coupon-code-discount",
            status_code=200,
            title=f"كود خصم {i} على المتجر - كوبوناتكم" * 2,
            meta_description="وصف ميتا طويل للصفحة " * 6,
            h1=f"كود خصم {i}",
            h1_count=1,
            canonical=f"https://bench.test/offer/{i}",
            robots_meta="index,follow",
            word_count=900,
            lang="ar",
            load_ms=420,
            schema_json={"@type": "Product", "name": f"offer {i}"},
            internal_links=[f"https://bench.test/offer/{i}-{k}" for k in range(60)],
            images_without_alt=3,
            content_hash="".join(rnd.choice(hexes) for _ in range(64)),
            shingles=["".join(rnd.choice(hexes) for _ in range(16)) for _ in range(64)],
            from_sitemap=True,
            redirect_chain=[],
            js_rendered=False,
            extras={"first_paragraph": "نص الفقرة الأولى " * 30,
                    "headings": [f"عنوان فرعي {k} " * 3 for k in range(10)],
                    "stats": {"words": 900, "links": 60}},
        ))
        if i % 200 == 0:
            db.commit()
    db.commit()
    return run


def measure(db, run_id, label):
    db.expire_all()
    import gc
    gc.collect()
    before = rss_mb()
    rows = db.query(Page).filter_by(crawl_run_id=run_id).all()
    got = len(rows)
    peak = rss_mb()
    # what the checks actually touch
    touched = sum(len(p.shingles or []) for p in rows)
    after_touch = rss_mb()
    print(f"{label}: rows={got} rss_before={before:.1f}MB rss_after_load={peak:.1f}MB "
          f"rss_after_touch={after_touch:.1f}MB delta_load={peak - before:.1f}MB "
          f"shingles={touched}")
    del rows
    gc.collect()
    print(f"{label}: rss_after_free={rss_mb():.1f}MB")
    return peak - before


def measure_light(db, run_id, label):
    db.expire_all()
    import gc
    gc.collect()
    before = rss_mb()
    rows = (db.query(Page)
            .filter_by(crawl_run_id=run_id)
            .options(load_only(Page.id, Page.url, Page.status_code, Page.title,
                               Page.meta_description, Page.h1, Page.h1_count,
                               Page.canonical, Page.robots_meta, Page.word_count,
                               Page.lang, Page.images_without_alt, Page.from_sitemap))
            .all())
    got = len(rows)
    peak = rss_mb()
    print(f"{label}: rows={got} rss_before={before:.1f}MB rss_after_load={peak:.1f}MB "
          f"delta_load={peak - before:.1f}MB")
    del rows
    gc.collect()
    print(f"{label}: rss_after_free={rss_mb():.1f}MB")


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    print(f"rss_start={rss_mb():.1f}MB")
    run = seed(db, n)
    print(f"rss_after_seed={rss_mb():.1f}MB (seed rows still in the session)")
    measure(db, run.id, f"full-load({n})")
    measure_light(db, run.id, f"light-load({n})")


if __name__ == "__main__":
    main()
