"""Standalone RankAce SEO & AI-search readiness analyzer package."""

from .crawler import CrawledPage, crawl_site, extract_page_data, fetch_text
from .fixes import build_prioritized_fixes, format_markdown_report, run_audit
from .readiness import analyse as analyse_readiness
from .technical import analyze_technical
from .validators import normalize_url, validate_url

__all__ = [
    "CrawledPage",
    "analyse_readiness",
    "analyze_technical",
    "build_prioritized_fixes",
    "crawl_site",
    "extract_page_data",
    "fetch_text",
    "format_markdown_report",
    "normalize_url",
    "run_audit",
    "validate_url",
]
