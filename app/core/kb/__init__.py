"""Knowledge base: the sourced rules behind every recommendation.

`store.ask(text)` answers which rules bear on a question or a page, each with
its source URL and the verbatim quote that supports it.
"""
from . import store  # noqa: F401
from .store import ask, index, reset, rule, stats  # noqa: F401

__all__ = ["ask", "index", "reset", "rule", "stats", "store"]
