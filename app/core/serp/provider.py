"""Which SERP provider answers for a project.

`serpapi.py` and `serper.py` expose the same four names (fetch, parse, account,
test_key), so the pull pipeline never learns which one answered. A project
stores its provider as the connection type, and adding one is a line here.
"""
from app.core.serp import serper, serpapi

PROVIDERS = {"serpapi": serpapi, "serper": serper}
LABELS = {"serpapi": "SerpApi", "serper": "Serper"}
DEFAULT = "serpapi"


def for_type(connection_type: str):
    """The module for a stored connection type, SerpApi when it is unknown."""
    return PROVIDERS.get((connection_type or "").strip().lower(), PROVIDERS[DEFAULT])


def label(connection_type: str) -> str:
    """What a stored snapshot calls the provider that produced it."""
    return LABELS.get((connection_type or "").strip().lower(), LABELS[DEFAULT])
