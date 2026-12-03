"""Which writable fields are advanced.

Advanced fields can break a live site if they are changed casually: a new slug
turns the old URL into a 404 unless a 301 redirect is in place, and replacing
the content replaces everything a page says. They stay locked per project until
the owner unlocks them on the change-review page, and every advanced change
carries its own warning before approval (Kareem review, 2026-12-04).
"""
ADVANCED_FIELDS = frozenset({"slug", "content"})

FLAG_KEY = "advanced_fields"


def is_advanced(field: str) -> bool:
    return (field or "").strip().lower() in ADVANCED_FIELDS
