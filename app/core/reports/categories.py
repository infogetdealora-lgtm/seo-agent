"""Report categories: which part of the site a check belongs to.

The audit registry groups checks by id only, so the report needs its own map
from check id to the four sections the report is read in. Anything not listed
falls back to "technical" (the catch-all for server/serving problems).
"""
CONTENT = "content"
PERFORMANCE = "performance"
LINKS = "links"
STRUCTURED = "structured"
TECHNICAL = "technical"
VISUAL = "visual"   # what the rendered page looks like (browser-measured)

CATEGORY_ORDER = [CONTENT, PERFORMANCE, LINKS, STRUCTURED, TECHNICAL, VISUAL]

CATEGORY_OF = {
    # content: what the page says and how it is titled
    "cit_long_paragraphs": CONTENT, "cit_no_direct_answer": CONTENT,
    "cit_no_evidence": CONTENT, "cit_no_question_headings": CONTENT,
    "cit_no_update_date": CONTENT, "text_truncated": CONTENT,
    "thin_page": CONTENT, "affiliate_thin": CONTENT, "affiliate_thin_unknown": CONTENT,
    "experience_signals_missing": CONTENT, "experience_unknown": CONTENT, "duplicate_content": CONTENT, "near_duplicate": CONTENT,
    "meta_missing": CONTENT, "meta_duplicate": CONTENT,
    "meta_too_long": CONTENT, "meta_too_short": CONTENT,
    "title_missing": CONTENT, "title_duplicate": CONTENT,
    "title_too_long": CONTENT, "title_too_short": CONTENT,
    "h1_missing": CONTENT, "h1_multiple": CONTENT, "empty_heading": CONTENT,
    "images_without_alt": CONTENT, "lang_dir_mismatch": CONTENT,
    # trust layer (knowledge base R97-R109): who is behind the site, who wrote
    # the page, and when. Every finding here is a content statement.
    "trust_about_missing": CONTENT, "trust_about_unlinked": CONTENT,
    "trust_about_unknown": CONTENT, "trust_contact_missing": CONTENT,
    "trust_contact_no_method": CONTENT, "trust_contact_unknown": CONTENT,
    "trust_author_missing": CONTENT, "trust_author_unknown": CONTENT,
    "trust_date_missing": CONTENT, "trust_date_unknown": CONTENT,
    "trust_entity_missing": STRUCTURED, "trust_entity_incomplete": STRUCTURED,
    "trust_entity_off_home": STRUCTURED, "trust_entity_unknown": STRUCTURED,
    "trust_reputation_missing": CONTENT, "trust_reputation_unknown": CONTENT,
    # performance
    "slow_page": PERFORMANCE,
    "meta_unsupported": TECHNICAL, "robots_meta_conflict": TECHNICAL,
    "css_js_blocked": TECHNICAL, "image_sitemap_missing": TECHNICAL,
    "skip_link_missing": TECHNICAL, "heading_level_skipped": TECHNICAL,
    "param_urls": LINKS,
    "cwv_lcp_slow": PERFORMANCE, "cwv_cls_high": PERFORMANCE,
    "cwv_inp_slow": PERFORMANCE, "cwv_not_measured": TECHNICAL,
    # links and crawl paths
    "broken_link": LINKS, "internal_broken_link": LINKS,
    "arabic_link_dead": LINKS, "link_unverified": LINKS,
    "redirect": LINKS, "redirect_chain": LINKS, "orphan_page": LINKS,
    "deep_page": LINKS, "arabic_slug_mismatch": LINKS,
    "canonical_conflict": LINKS, "canonical_missing": LINKS,
    "hreflang_no_xdefault": LINKS, "hreflang_unknown": LINKS,
    # structured data and social cards
    "schema_missing": STRUCTURED, "schema_invalid": STRUCTURED,
    "schema_generic_only": STRUCTURED, "schema_type_missing": STRUCTURED,
    "video_schema_missing": STRUCTURED, "sameas_missing": STRUCTURED,
    "og_twitter_missing": STRUCTURED,
    "schema_text_mismatch": STRUCTURED, "schema_text_unknown": STRUCTURED,
    # visual: measured on the rendered page at 1440 / 390 / 320
    "vis_page_hscroll": VISUAL, "vis_overflow_right": VISUAL,
    "vis_overflow_left": VISUAL, "vis_fixed_width": VISUAL,
    "vis_clipped_container": VISUAL,
    "vis_contrast_text": VISUAL, "vis_contrast_large": VISUAL,
    "vis_contrast_placeholder": VISUAL, "vis_contrast_link": VISUAL,
    "vis_grid_uneven": VISUAL, "vis_grid_gap": VISUAL, "vis_grid_orphan": VISUAL,
    "vis_clip_ellipsis": VISUAL, "vis_clip_vertical": VISUAL,
    "vis_clip_line_clamp": VISUAL,
    # serving/crawl: robots.txt could not be read at all (RFC 9309 2.3.1.4)
    "robots_unreachable": TECHNICAL, "robots_missing": TECHNICAL,
    "js_content_only": TECHNICAL, "js_render_unknown": TECHNICAL,
    "vis_brand_off_color": VISUAL, "vis_brand_many_accents": VISUAL,
    # accessibility, measured on the rendered page (WCAG 2.4.7 / 2.4.4 / 2.5.8)
    "vis_focus_missing": VISUAL, "vis_link_purpose": VISUAL,
    "vis_touch_small": VISUAL,
}


def category_of(check_id: str) -> str:
    return CATEGORY_OF.get(check_id, TECHNICAL)
