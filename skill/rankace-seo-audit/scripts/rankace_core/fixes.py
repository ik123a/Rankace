"""Prioritized fix generation with page-level evidence and full audit runner."""

from collections import defaultdict

from .crawler import crawl_site, fetch_text
from .readiness import analyse as analyse_readiness
from .technical import analyze_technical

PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}

FIX_TEMPLATES: dict[str, dict] = {
    "broken_link": {
        "title": "Fix broken URLs returning HTTP 4xx/5xx",
        "priority": "critical",
        "effort": "low",
        "score": 96,
        "why": "Broken pages waste crawl budget, break user journeys, and leak link equity.",
        "action": "Restore the missing page, fix the internal link pointing to it, or add a 301 redirect.",
    },
    "fetch_error": {
        "title": "Resolve unreachable or timing-out URLs",
        "priority": "high",
        "effort": "medium",
        "score": 93,
        "why": "Crawlers and AI answer engines cannot index or cite pages that fail to respond.",
        "action": "Check server availability, TLS/DNS configuration, or firewall rules blocking crawlers.",
    },
    "client_rendered_shell": {
        "title": "Server-render JavaScript app shell pages",
        "priority": "high",
        "effort": "medium",
        "score": 92,
        "why": "Empty JS mount points deliver almost no HTML text to search bots, AI assistants, or social unfurlers.",
        "action": "Enable SSR/SSG or pre-rendering so primary content and headings ship in the initial HTML response.",
    },
    "not_https": {
        "title": "Serve all pages over HTTPS",
        "priority": "high",
        "effort": "low",
        "score": 91,
        "why": "Plain HTTP triggers browser warnings, leaks trust signals, and hurts crawlability.",
        "action": "Install a TLS certificate and 301-redirect all HTTP traffic to HTTPS.",
    },
    "missing_title": {
        "title": "Add missing <title> tags",
        "priority": "high",
        "effort": "low",
        "score": 90,
        "why": "Title tags are one of the strongest on-page topical signals and drive search click-through rate.",
        "action": "Add a unique, descriptive 50-60 character <title> to each affected page.",
    },
    "missing_h1": {
        "title": "Add a primary <h1> heading",
        "priority": "high",
        "effort": "low",
        "score": 88,
        "why": "A clear <h1> establishes the main subject of the page for search and AI summarization.",
        "action": "Add one descriptive <h1> near the top of the main content area.",
    },
    "missing_meta": {
        "title": "Add missing meta descriptions",
        "priority": "high",
        "effort": "low",
        "score": 84,
        "why": "Missing meta descriptions force search engines to stitch together unpredictable snippets.",
        "action": "Write unique 140-160 character meta descriptions summarizing each page's value.",
    },
    "noindex": {
        "title": "Verify intentionality of noindex pages",
        "priority": "medium",
        "effort": "low",
        "score": 82,
        "why": "Pages marked noindex/none are excluded from search results even if internally linked.",
        "action": "Remove noindex if the page should rank, or stop linking to it internally if intentionally private.",
    },
    "thin_content": {
        "title": "Expand thin pages (<200 words)",
        "priority": "medium",
        "effort": "medium",
        "score": 80,
        "why": "Thin pages rarely satisfy search intent or give AI answer engines enough substance to cite.",
        "action": "Add clear explanations, examples, FAQs, or structured details to reach meaningful depth.",
    },
    "duplicate_title": {
        "title": "Deduplicate identical <title> tags",
        "priority": "medium",
        "effort": "low",
        "score": 78,
        "why": "Identical titles across URLs blur topical distinction and compete in search results.",
        "action": "Give each URL a distinct <title> reflecting its specific topic.",
    },
    "short_title": {
        "title": "Expand overly short <title> tags (<30 chars)",
        "priority": "medium",
        "effort": "low",
        "score": 75,
        "why": "Very short titles miss descriptive keywords and context.",
        "action": "Expand titles toward 50-60 characters with clear topic + brand context.",
    },
    "long_title": {
        "title": "Trim overly long <title> tags (>65 chars)",
        "priority": "medium",
        "effort": "low",
        "score": 72,
        "why": "Search engines truncate long titles mid-phrase in results.",
        "action": "Put key terms first and tighten titles under 60-65 characters.",
    },
    "multiple_h1": {
        "title": "Consolidate multiple <h1> tags to one per page",
        "priority": "medium",
        "effort": "low",
        "score": 71,
        "why": "Multiple <h1> headings dilute the primary topical heading signal.",
        "action": "Keep a single <h1> for the page title and convert secondary headings to <h2>.",
    },
    "missing_alt": {
        "title": "Add descriptive alt text to images",
        "priority": "medium",
        "effort": "low",
        "score": 70,
        "why": "Alt attributes improve accessibility, image search visibility, and multimodal context.",
        "action": "Add concise descriptive alt text to informative images (use role='presentation' for decorative ones).",
    },
    "slow_page": {
        "title": "Speed up slow-responding pages (>3s)",
        "priority": "medium",
        "effort": "medium",
        "score": 69,
        "why": "Slow TTFB/HTML responses reduce crawl efficiency and hurt user experience.",
        "action": "Enable HTML/page caching, optimize backend queries, or serve static pages from a CDN.",
    },
    "missing_canonical": {
        "title": "Add canonical <link> tags",
        "priority": "low",
        "effort": "low",
        "score": 60,
        "why": "Self-referencing canonicals prevent duplicate-URL dilution from query params or trailing slashes.",
        "action": "Add <link rel='canonical' href='...'> pointing to each page's preferred URL.",
    },
    "missing_schema": {
        "title": "Add JSON-LD structured data",
        "priority": "low",
        "effort": "medium",
        "score": 58,
        "why": "JSON-LD helps search engines and AI systems extract entities, articles, FAQs, and organization details.",
        "action": "Add Organization/WebSite JSON-LD on the root and Article/FAQPage/Product where appropriate.",
    },
    "low_value_schema": {
        "title": "Upgrade JSON-LD to rich-result schema types",
        "priority": "low",
        "effort": "low",
        "score": 54,
        "why": "Using standard rich-result types (Article, FAQPage, BreadcrumbList, Product) improves eligibility for enhanced displays.",
        "action": "Include BreadcrumbList, Article, FAQPage, or Product schema alongside generic types.",
    },
    "short_meta": {
        "title": "Expand short meta descriptions (<70 chars)",
        "priority": "low",
        "effort": "low",
        "score": 52,
        "why": "Very short descriptions rarely summarize the page well enough to prevent snippet rewrites.",
        "action": "Expand meta descriptions to ~140-160 characters.",
    },
    "long_meta": {
        "title": "Tighten long meta descriptions (>160 chars)",
        "priority": "low",
        "effort": "low",
        "score": 50,
        "why": "Meta descriptions over 160 characters often truncate in search snippets.",
        "action": "Lead with the core takeaway and trim under 160 characters.",
    },
    "duplicate_meta": {
        "title": "Write unique meta descriptions across pages",
        "priority": "low",
        "effort": "low",
        "score": 49,
        "why": "Repeated descriptions across URLs reduce snippet relevance.",
        "action": "Tailor each page's meta description to its unique content.",
    },
    "heading_structure": {
        "title": "Break up long pages with <h2> subheadings",
        "priority": "low",
        "effort": "low",
        "score": 48,
        "why": "Subheadings help readers scan and let search/AI parsers extract section-level answers.",
        "action": "Add descriptive <h2> sections across long-form pages (>400 words).",
    },
    "missing_og": {
        "title": "Add Open Graph og:title metadata",
        "priority": "low",
        "effort": "low",
        "score": 45,
        "why": "Without og:title, link previews fall back to raw <title> tags with no sharing control.",
        "action": "Add <meta property='og:title' content='...'> in <head>.",
    },
    "deep_page": {
        "title": "Flatten deep crawl architecture (depth >= 4)",
        "priority": "low",
        "effort": "medium",
        "score": 44,
        "why": "Pages buried 4+ clicks from the homepage receive weaker crawl priority and internal link equity.",
        "action": "Link important deep pages from hub pages, navigation, or HTML sitemaps.",
    },
    "oversized_page": {
        "title": "Consider splitting oversized pages (>5,000 words)",
        "priority": "low",
        "effort": "medium",
        "score": 40,
        "why": "Very long pages can dilute topical focus across unrelated subtopics.",
        "action": "Split distinct subtopics into focused pages linked from a clear hub.",
    },
}


def build_prioritized_fixes(
    issues: list[dict], readiness: dict, *, max_fixes: int = 8, max_evidence: int = 4
) -> list[dict]:
    """Combine technical issues and AI-search readiness signals into a short prioritized fix list."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for issue in issues:
        grouped[issue["check"]].append(issue)

    fixes: list[dict] = []
    for check, items in grouped.items():
        tpl = FIX_TEMPLATES.get(check)
        if not tpl:
            continue
        evidence = [item.get("evidence") or item["page_url"] for item in items[:max_evidence]]
        if len(items) > max_evidence:
            evidence.append(f"...and {len(items) - max_evidence} more page(s)")
        fixes.append(
            {
                "id": check,
                "source": "technical_seo",
                "title": tpl["title"],
                "priority": tpl["priority"],
                "effort": tpl["effort"],
                "score": tpl["score"],
                "affected_pages": len(items),
                "why": tpl["why"],
                "action": tpl["action"],
                "evidence": evidence,
            }
        )

    readiness_map = {
        "answer_crawlers": ("high", "low", 94),
        "sitemap": ("medium", "low", 81),
        "robots": ("low", "low", 59),
        "llms_txt": ("low", "low", 55),
    }
    origin = readiness.get("origin", "")
    for sig in readiness.get("signals", []):
        key = sig["key"]
        if sig["status"] == "pass" or key not in readiness_map:
            continue
        priority, effort, score = readiness_map[key]
        if sig["status"] == "fail" and priority == "medium":
            priority = "high"
            score += 6
        fixes.append(
            {
                "id": f"ai_{key}",
                "source": "ai_readiness",
                "title": sig["label"],
                "priority": priority,
                "effort": effort,
                "score": score,
                "affected_pages": readiness.get("pages_measured", 0),
                "why": sig["detail"],
                "action": sig["advice"],
                "evidence": [f"{origin} -> {sig['detail']}"],
            }
        )

    fixes.sort(key=lambda f: (PRIORITY_ORDER.get(f["priority"], 2), -f["score"], -f["affected_pages"]))
    return fixes[:max_fixes]


def run_audit(
    url: str,
    *,
    max_pages: int = 15,
    max_depth: int = 2,
    timeout_seconds: int = 12,
    respect_robots: bool = True,
    delay_seconds: float = 0.3,
    max_fixes: int = 8,
) -> dict:
    """Crawl `url` and return technical SEO findings, AI-search readiness, and prioritized fixes."""
    pages, meta = crawl_site(
        url,
        max_pages=max_pages,
        max_depth=max_depth,
        timeout_seconds=timeout_seconds,
        respect_robots=respect_robots,
        delay_seconds=delay_seconds,
    )
    origin = meta["origin"]
    sitemap_status, sitemap_text = fetch_text(f"{origin}/sitemap.xml", timeout=min(timeout_seconds, 10))
    llms_status, llms_text = fetch_text(f"{origin}/llms.txt", timeout=min(timeout_seconds, 10))

    issues, tech_breakdown = analyze_technical(pages)
    readiness = analyse_readiness(
        origin=origin,
        robots_text=meta["robots_text"],
        robots_status=meta["robots_status"],
        sitemap_text=sitemap_text,
        sitemap_status=sitemap_status,
        llms_text=llms_text,
        llms_status=llms_status,
        pages=pages,
    )
    fixes = build_prioritized_fixes(issues, readiness, max_fixes=max_fixes)

    checked_pages = [
        {
            "url": p.url,
            "status_code": p.status_code,
            "load_time_ms": p.load_time_ms,
            "depth": p.depth,
            "title": p.title,
            "title_length": len(p.title),
            "meta_description_length": len(p.meta_description),
            "h1_count": p.h1_count,
            "word_count": p.word_count,
            "images_missing_alt": p.images_missing_alt,
            "indexable": p.indexable,
            "schema_types": p.schema_types,
            "is_spa_shell": p.is_spa_shell,
        }
        for p in pages
    ]

    return {
        "target_url": meta["canonical_start_url"],
        "origin": origin,
        "crawler": {
            "engine": meta["engine"],
            "pages_checked": len(pages),
            "robots_skipped": meta["robots_skipped"],
            "respect_robots": respect_robots,
        },
        "scores": {
            "technical_seo": tech_breakdown["technical"],
            "ai_readiness": readiness["score"],
        },
        "prioritized_fixes": fixes,
        "technical_issues": issues,
        "ai_readiness": readiness,
        "pages_checked": checked_pages,
    }


def format_markdown_report(report: dict) -> str:
    """Format an audit result into a concise Markdown report with page-level evidence."""
    lines: list[str] = []
    lines.append(f"# RankAce SEO & AI-Readiness Audit: {report['target_url']}")
    lines.append("")
    scores = report["scores"]
    crawler = report["crawler"]
    lines.append(
        f"- **Technical SEO Score:** {scores['technical_seo']}/100  "
        f"| **AI-Search Readiness:** {scores['ai_readiness']}/100  "
        f"| **Pages Checked:** {crawler['pages_checked']} "
        f"(engine: `{crawler['engine']}`, robots respected: `{crawler['respect_robots']}`)"
    )
    lines.append("")

    fixes = report["prioritized_fixes"]
    lines.append(f"## Prioritized Fixes ({len(fixes)})")
    if not fixes:
        lines.append("No technical SEO or AI-readiness issues detected on the crawled pages.")
    else:
        for idx, fix in enumerate(fixes, start=1):
            lines.append(
                f"{idx}. **[{fix['priority'].upper()}] {fix['title']}** "
                f"(effort: {fix['effort']}, affected: {fix['affected_pages']} page(s))"
            )
            lines.append(f"   - **Action:** {fix['action']}")
            lines.append(f"   - **Why:** {fix['why']}")
            for ev in fix["evidence"]:
                lines.append(f"   - **Evidence:** `{ev}`")
    lines.append("")

    readiness = report["ai_readiness"]
    lines.append(f"## AI-Search Readiness ({readiness['score']}/100)")
    for sig in readiness["signals"]:
        badge = sig["status"].upper()
        lines.append(f"- **[{badge}] {sig['label']}:** {sig['detail']}")
    lines.append("")

    lines.append("### AI Crawler Policy (`robots.txt`)")
    for bot in readiness["answer_crawlers"]:
        lines.append(f"- `{bot['name']}` ({bot['purpose']}): **{bot['policy']}**")
    for bot in readiness["training_crawlers"]:
        lines.append(f"- `{bot['name']}` ({bot['purpose']}): {bot['policy']}")
    lines.append("")

    lines.append("## Pages Checked")
    for p in report["pages_checked"]:
        lines.append(
            f"- `{p['url']}` — HTTP {p['status_code']}, {p['load_time_ms']}ms, "
            f"{p['word_count']} words, title {p['title_length']} chars, "
            f"H1s: {p['h1_count']}, schema: {p['schema_types'] or 'none'}"
        )
    return "\n".join(lines)
