"""robots.txt conformance: the four properties RFC 9309 and Google rely on.

These are the properties the knowledge base cites (R03): the longest matching
rule wins, Allow wins a tie, the `*` group is used only when no group names the
agent, and multiple groups for one agent are combined.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.geo import crawlers  # noqa: E402


def rules(text, agent="Googlebot"):
    return crawlers.rules_for(crawlers.parse_robots(text), agent)[0]


def test_longest_matching_rule_wins():
    text = "User-agent: *\nDisallow: /private\nAllow: /private/public\n"
    r = rules(text)
    assert not crawlers.is_allowed(r, "/private/x")
    assert crawlers.is_allowed(r, "/private/public/page")


def test_allow_wins_a_tie():
    text = "User-agent: *\nDisallow: /page\nAllow: /page\n"
    assert crawlers.is_allowed(rules(text), "/page")


def test_the_star_group_applies_only_without_a_specific_group():
    text = ("User-agent: *\nDisallow: /\n\n"
            "User-agent: Googlebot\nDisallow: /only-google\n")
    google = rules(text, "Googlebot")
    assert crawlers.is_allowed(google, "/anything")
    assert not crawlers.is_allowed(google, "/only-google/x")
    other = rules(text, "Bingbot")
    assert not crawlers.is_allowed(other, "/anything")


def test_groups_for_the_same_agent_are_combined():
    text = ("User-agent: Googlebot\nDisallow: /a\n\n"
            "User-agent: Googlebot\nDisallow: /b\n")
    r = rules(text)
    assert not crawlers.is_allowed(r, "/a/x")
    assert not crawlers.is_allowed(r, "/b/x")
    assert crawlers.is_allowed(r, "/c/x")


def test_end_anchor_is_honoured():
    text = "User-agent: *\nDisallow: /*.pdf$\n"
    r = rules(text)
    assert not crawlers.is_allowed(r, "/docs/file.pdf")
    assert crawlers.is_allowed(r, "/docs/file.pdf.html")


def test_comments_and_blank_lines_are_ignored():
    text = "# hello\n\nUser-agent: *  # everyone\nDisallow: /x  # secret\n"
    assert not crawlers.is_allowed(rules(text), "/x")


# --- RFC 9309 2.3.1.4: what a status code means for the crawl rules ---------
from app.core.crawler.robots import classify_robots_status, robots_policy  # noqa: E402

BASE = "https://shop.example/"


def test_2xx_is_available_and_uses_the_file():
    rp, kind = robots_policy(200, "User-agent: *\nDisallow: /private\n", BASE)
    assert kind == "available"
    assert not rp.can_fetch("SEOAgentBot/0.1", BASE + "private/x")
    assert rp.can_fetch("SEOAgentBot/0.1", BASE + "public")


def test_4xx_is_unavailable_and_allows_the_crawl():
    for status in (400, 401, 403, 404, 410):
        rp, kind = robots_policy(status, "", BASE)
        assert kind == "unavailable", status
        assert rp.can_fetch("SEOAgentBot/0.1", BASE + "anything")


def test_5xx_429_and_network_failure_are_unreachable_and_disallow_everything():
    for status in (429, 500, 502, 503, 504, None):
        rp, kind = robots_policy(status, "", BASE)
        assert kind == "unreachable", status
        assert not rp.can_fetch("SEOAgentBot/0.1", BASE + "anything"), status


def test_unreachable_is_its_own_state_not_missing():
    # The old code called every non-200 "robots_missing"; a 503 must not be
    # reported as a missing file, because the site does have one.
    assert classify_robots_status(503) == "unreachable"
    assert classify_robots_status(404) == "unavailable"
    assert classify_robots_status(503) != classify_robots_status(404)


def test_unreachable_issue_is_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401  (registers every check)
    from app.core.audit.base import REGISTRY
    from app.core.reports.categories import category_of
    assert "robots_unreachable" in REGISTRY
    assert REGISTRY["robots_unreachable"].severity == "medium"
    assert category_of("robots_unreachable") == "technical"
