"""Technical SEO analyzer for crawled RankAce pages."""

from collections import Counter


def analyze_technical(pages: list) -> tuple[list[dict], dict]:
    """Inspect crawled pages for technical SEO defects and compute a 0-100 technical score."""
    issues: list[dict] = []
    titles = Counter(p.title for p in pages if p.title)
    metas = Counter(p.meta_description for p in pages if p.meta_description)

    def add(url: str, check: str, severity: str, message: str, evidence: str = "") -> None:
        issues.append(
            {
                "page_url": url,
                "check": check,
                "severity": severity,
                "message": message,
                "evidence": evidence or message,
            }
        )

    for p in pages:
        if p.status_code == 0:
            add(
                p.url,
                "fetch_error",
                "high",
                "Page could not be fetched (timeout/connection error).",
                f"{p.url} -> connection/timeout error",
            )
            continue
        if p.status_code >= 400:
            add(
                p.url,
                "broken_link",
                "critical",
                f"Page returns HTTP {p.status_code}.",
                f"{p.url} -> HTTP {p.status_code}",
            )
            continue

        if not p.title:
            add(p.url, "missing_title", "high", "Missing <title> tag.", f"{p.url} -> <title> missing")
        elif len(p.title) < 30:
            add(
                p.url,
                "short_title",
                "medium",
                f"Title too short ({len(p.title)} chars). Aim 50-60.",
                f'{p.url} -> "{p.title}" ({len(p.title)} chars)',
            )
        elif len(p.title) > 65:
            add(
                p.url,
                "long_title",
                "medium",
                f"Title too long ({len(p.title)} chars). May truncate in SERPs.",
                f'{p.url} -> "{p.title[:70]}..." ({len(p.title)} chars)',
            )

        if not p.meta_description:
            add(
                p.url,
                "missing_meta",
                "high",
                "Missing meta description.",
                f"{p.url} -> <meta name='description'> missing",
            )
        elif len(p.meta_description) > 160:
            add(
                p.url,
                "long_meta",
                "low",
                "Meta description over 160 chars may truncate.",
                f"{p.url} -> {len(p.meta_description)} chars",
            )
        elif len(p.meta_description) < 70:
            add(
                p.url,
                "short_meta",
                "low",
                f"Meta description very short ({len(p.meta_description)} chars). Aim 150-160.",
                f'{p.url} -> "{p.meta_description}" ({len(p.meta_description)} chars)',
            )

        if not p.h1:
            add(p.url, "missing_h1", "high", "Missing H1 heading.", f"{p.url} -> no <h1> found")
        elif p.h1_count > 1:
            add(
                p.url,
                "multiple_h1",
                "medium",
                f"{p.h1_count} H1 headings on one page; use a single H1 and H2 for subtopics.",
                f"{p.url} -> {p.h1_count} <h1> elements",
            )

        if len(p.h2_list) == 0 and p.word_count > 400:
            add(
                p.url,
                "heading_structure",
                "low",
                "Long page with no H2 subheadings.",
                f"{p.url} -> {p.word_count} words, 0 <h2> elements",
            )

        if not p.canonical:
            add(
                p.url,
                "missing_canonical",
                "low",
                "No canonical tag found.",
                f"{p.url} -> <link rel='canonical'> missing",
            )

        if not p.indexable:
            add(
                p.url,
                "noindex",
                "medium",
                "Page has noindex and will not appear in search results.",
                f"{p.url} -> meta robots contains noindex/none",
            )

        if p.images_missing_alt > 0:
            add(
                p.url,
                "missing_alt",
                "medium",
                f"{p.images_missing_alt} image(s) missing alt text.",
                f"{p.url} -> {p.images_missing_alt}/{p.images_total} images missing alt",
            )

        if p.word_count < 200 and p.status_code == 200:
            add(
                p.url,
                "thin_content",
                "medium",
                f"Thin content ({p.word_count} words).",
                f"{p.url} -> {p.word_count} words",
            )
        if p.word_count > 5000:
            add(
                p.url,
                "oversized_page",
                "low",
                f"Very large page ({p.word_count} words); consider splitting.",
                f"{p.url} -> {p.word_count} words",
            )

        if not p.url.startswith("https://") and p.url.startswith("http://"):
            add(
                p.url,
                "not_https",
                "high",
                "Page served over HTTP, not HTTPS.",
                f"{p.url} -> plain HTTP",
            )

        if p.depth >= 4:
            add(
                p.url,
                "deep_page",
                "low",
                f"Page buried at depth {p.depth}; important pages should be within 3 clicks.",
                f"{p.url} -> crawl depth {p.depth}",
            )

        if p.load_time_ms > 3000:
            add(
                p.url,
                "slow_page",
                "medium",
                f"Slow response ({p.load_time_ms}ms).",
                f"{p.url} -> {p.load_time_ms} ms",
            )

        if titles[p.title] > 1 and p.title:
            add(
                p.url,
                "duplicate_title",
                "medium",
                "Duplicate title tag across multiple pages.",
                f'{p.url} -> shares "{p.title[:60]}" ({titles[p.title]} pages)',
            )

        if metas[p.meta_description] > 1 and p.meta_description:
            add(
                p.url,
                "duplicate_meta",
                "low",
                "Duplicate meta description across multiple pages.",
                f'{p.url} -> shares meta description across {metas[p.meta_description]} pages',
            )

        if getattr(p, "is_spa_shell", False):
            add(
                p.url,
                "client_rendered_shell",
                "high",
                "Body HTML is an empty JavaScript mount point (<30 words). Content only "
                "appears after hydration; crawlers and unfurlers may see nothing.",
                f"{p.url} -> {p.word_count} words in initial HTML (JS app shell)",
            )

        if not p.schema_types:
            add(
                p.url,
                "missing_schema",
                "low",
                "No JSON-LD structured data found. Schema markup unlocks rich results "
                "(FAQ, Article, Breadcrumb, Product).",
                f"{p.url} -> 0 JSON-LD blocks",
            )
        else:
            rich_types = {
                "FAQPage",
                "Article",
                "BlogPosting",
                "NewsArticle",
                "Product",
                "BreadcrumbList",
                "Recipe",
                "HowTo",
                "LocalBusiness",
                "Organization",
                "Event",
                "VideoObject",
                "AggregateRating",
            }
            if not (set(p.schema_types) & rich_types):
                add(
                    p.url,
                    "low_value_schema",
                    "low",
                    f"Structured data present ({', '.join(p.schema_types[:3])}) but no "
                    "rich-result type; FAQPage/Article/BreadcrumbList render as enhanced results.",
                    f"{p.url} -> schema types: {', '.join(p.schema_types[:5])}",
                )

        if not p.og_title:
            add(
                p.url,
                "missing_og",
                "low",
                "No og:title. Social shares fall back to the <title>, losing preview control.",
                f"{p.url} -> og:title missing",
            )

    total = max(len(pages), 1)
    critical = sum(1 for i in issues if i["severity"] == "critical")
    high = sum(1 for i in issues if i["severity"] == "high")
    penalty = min(100, critical * 12 + high * 5 + len(issues))
    technical = max(0, 100 - penalty)
    breakdown = {"technical": round(technical, 1), "pages": total, "issues": len(issues)}
    return issues, breakdown
