"""Duplicate + near-duplicate content (hash + shingle Jaccard)."""
from ..base import register, Check

NEAR_DUP_THRESHOLD = 0.80  # template-stripped main content; shells alone score 0.75-0.82 cross-page
MIN_WORDS_FOR_SIMILARITY = 30  # shell/thin pages: nothing meaningful to compare


def run(ctx):
    out = []
    by_hash: dict[str, list] = {}
    pages = sorted((p for p in ctx.ok_pages
                    if (p.word_count or 0) >= MIN_WORDS_FOR_SIMILARITY),
                   key=lambda p: p.url or "")
    for p in pages:
        by_hash.setdefault(p.content_hash, []).append(p)
    for h, group in by_hash.items():
        group = sorted(group, key=lambda p: p.url or "")
        if len(group) > 1:
            for p in group:
                out.append({"check_id": "duplicate_content", "severity": "high",
                            "page_id": p.id,
                            "details": {"url": p.url,
                                        "duplicates": [x.url for x in group]}})
    for i, a in enumerate(pages):
        sa = set(a.shingles or [])
        if not sa:
            continue
        for b in pages[i + 1:]:
            if a.content_hash == b.content_hash:
                continue
            sb = set(b.shingles or [])
            if not sb:
                continue
            j = len(sa & sb) / len(sa | sb)
            if j >= NEAR_DUP_THRESHOLD:
                out.append({"check_id": "near_duplicate", "severity": "medium",
                            "page_id": b.id,
                            "details": {"url": b.url, "similar_to": a.url,
                                        "similarity": round(j, 3)}})
    return out


register(Check("duplicate_content", "high", "محتوى مكرر بالكامل", "Duplicate content",
               "صفحات بنص متطابق تمامًا.", "Pages with 100% identical text.",
               "وحّدها باستخدام canonical أو إعادة توجيه، أو فرّق بين محتواها.", "Consolidate with canonical/redirect or differentiate.", run))
register(Check("near_duplicate", "medium", "محتوى شبه مكرر", "Near-duplicate content",
               "صفحات متشابهة جدًا في النص.", "Pages with very similar text.",
               "فرّق بين المحتوى أو ادمج الصفحات.", "Differentiate or merge the pages.", run))
