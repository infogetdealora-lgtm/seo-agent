"""JSON-LD schema generation + validation (Phase 1, item 3).

Generates best-effort JSON-LD from crawled page data and validates the
required properties per @type. Supported types (research report 3.2):
Article, FAQPage, HowTo, Organization, Product, Person (author), sameAs.
Missing required fields are reported by validate() so the UI can flag
what the user still has to fill before pasting the snippet."""

REQUIRED = {
    "Article": ["headline"],
    "FAQPage": ["mainEntity"],
    "HowTo": ["name", "step"],
    "Organization": ["name", "url"],
    "Product": ["name"],
    "Person": ["name"],
}


def generate_organization(name: str, base_url: str, same_as=None,
                          logo: str = "") -> dict:
    out = {"@context": "https://schema.org", "@type": "Organization",
           "name": name, "url": base_url}
    if logo:
        out["logo"] = logo
    if same_as:
        out["sameAs"] = list(same_as)
    return out


def generate_person(name: str, url: str = "", same_as=None) -> dict:
    out = {"@context": "https://schema.org", "@type": "Person", "name": name}
    if url:
        out["url"] = url
    if same_as:
        out["sameAs"] = list(same_as)
    return out


def generate_article(page_url: str, title: str, description: str = "",
                     date_published: str = "", date_modified: str = "",
                     author_name: str = "", author_url: str = "") -> dict:
    out = {"@context": "https://schema.org", "@type": "Article",
           "headline": (title or "")[:110], "mainEntityOfPage": page_url}
    if description:
        out["description"] = description[:300]
    if date_published:
        out["datePublished"] = date_published
    if date_modified:
        out["dateModified"] = date_modified
    if author_name:
        author = {"@type": "Person", "name": author_name}
        if author_url:
            author["url"] = author_url
        out["author"] = author
    return out


def generate_faqpage(faq_pairs) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": q,
                 "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in ((p.get("q", ""), p.get("a", "")) for p in faq_pairs)
                if q and a]}


def generate_howto(name: str, steps, description: str = "") -> dict:
    out = {"@context": "https://schema.org", "@type": "HowTo", "name": name,
           "step": [{"@type": "HowToStep", "position": i + 1, "text": st}
                    for i, st in enumerate(steps) if st]}
    if description:
        out["description"] = description[:300]
    return out


def generate_product(name: str, description: str = "", brand: str = "",
                     price: str = "", currency: str = "") -> dict:
    out = {"@context": "https://schema.org", "@type": "Product", "name": name}
    if description:
        out["description"] = description[:300]
    if brand:
        out["brand"] = {"@type": "Brand", "name": brand}
    if price:
        out["offers"] = {"@type": "Offer", "price": price,
                         "priceCurrency": currency or "EGP",
                         "availability": "https://schema.org/InStock"}
    return out


def validate(schema) -> list[str]:
    """Returns a list of problems; empty list = valid snippet."""
    problems = []
    if not isinstance(schema, dict):
        return ["schema is not an object"]
    if schema.get("@context") != "https://schema.org":
        problems.append("@context must be https://schema.org")
    stype = schema.get("@type")
    if not stype:
        problems.append("missing @type")
        return problems
    for field in REQUIRED.get(stype, []):
        if not schema.get(field):
            problems.append(f"missing required field: {field}")
    if stype == "FAQPage":
        if not schema.get("mainEntity"):
            problems.append("FAQPage needs at least one Question")
        else:
            for i, ent in enumerate(schema["mainEntity"]):
                if not ent.get("name") or not (ent.get("acceptedAnswer") or {}).get("text"):
                    problems.append(f"question #{i+1} missing name or answer")
    if stype == "HowTo" and not schema.get("step"):
        problems.append("HowTo needs at least one step")
    try:
        import json
        json.dumps(schema, ensure_ascii=False)
    except (TypeError, ValueError) as e:
        problems.append(f"not JSON-serializable: {e}")
    return problems


def build_for_page(page, project) -> dict | None:
    """Pick the best schema type for a crawled page and generate it."""
    ex = page.extras or {}
    if len(ex.get("faq_pairs") or []) >= 2:
        return generate_faqpage(ex["faq_pairs"])
    if (page.word_count or 0) >= 300 and page.title:
        return generate_article(
            page_url=page.url, title=page.title,
            description=page.meta_description or "",
            date_published=ex.get("date_published") or "",
            date_modified=ex.get("date_modified") or "")
    return None
