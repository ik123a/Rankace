"""Unit and CLI tests for the standalone RankAce SEO & AI-Readiness skill."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from rankace_core.crawler import CrawledPage, _count_in_links, _extract_with_stdlib  # noqa: E402
from rankace_core.fixes import build_prioritized_fixes, format_markdown_report, run_audit  # noqa: E402
from rankace_core.readiness import analyse as analyse_readiness  # noqa: E402
from rankace_core.technical import analyze_technical  # noqa: E402
from rankace_core.validators import normalize_url, validate_url  # noqa: E402


class SkillAuditTests(unittest.TestCase):
    def test_validators_and_ssrf_guard(self):
        self.assertEqual(validate_url("example.com"), "https://example.com")
        for bad in ("http://localhost:8000", "http://127.0.0.1:8000", "https://api.internal/v1"):
            with self.assertRaises(ValueError):
                validate_url(bad)

        self.assertEqual(
            normalize_url("https://example.com", "/about#team"),
            "https://example.com/about",
        )
        self.assertIsNone(normalize_url("https://example.com", "https://other.com/x"))
        self.assertIsNone(normalize_url("https://example.com", "/report.pdf"))

    def test_stdlib_html_extractor(self):
        html = """<!DOCTYPE html>
        <html>
        <head>
            <title>RankAce SEO Audit Tool</title>
            <meta name="Description" content="Automated SEO and AI-search readiness audit.">
            <link rel="canonical" href="https://example.com/audit">
            <meta name="RoBoTs" content="index, follow">
            <meta property="og:title" content="RankAce Audit">
            <script type="application/ld+json">
            {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "RankAce"}
            </script>
        </head>
        <body>
            <a href="/pricing">Pricing</a>
            <a href="https://external.org/docs">External</a>
            <h1>Main <span>Heading</span></h1>
            <h2>Technical Checks</h2>
            <p>RankAce inspects technical SEO signals and AI crawler policies accurately.</p>
            <img src="/a.png" alt="Diagram">
            <img src="/b.png">
            <img src="/c.png" role="presentation">
        </body>
        </html>"""
        page = _extract_with_stdlib(
            html, "https://example.com/", 200, 42, 0, "https://example.com/"
        )
        self.assertEqual(page.title, "RankAce SEO Audit Tool")
        self.assertEqual(page.meta_description, "Automated SEO and AI-search readiness audit.")
        self.assertEqual(page.canonical, "https://example.com/audit")
        self.assertTrue(page.indexable)
        self.assertEqual(page.h1, "Main Heading")
        self.assertEqual(page.h1_count, 1)
        self.assertEqual(page.h2_list, ["Technical Checks"])
        self.assertEqual(page.images_total, 3)
        self.assertEqual(page.images_missing_alt, 1)
        self.assertEqual(page.schema_types, ["SoftwareApplication"])
        self.assertEqual(page.og_title, "RankAce Audit")
        self.assertEqual(page.internal_links, 1)
        self.assertEqual(page.external_links, 1)
        self.assertFalse(page.is_spa_shell)

    def test_stdlib_spa_shell_and_noindex(self):
        html = (
            '<html><head><meta name="robots" content="NOINDEX">'
            '<title>App</title></head><body><div id="__next"></div></body></html>'
        )
        page = _extract_with_stdlib(
            html, "https://example.com/app", 200, 15, 1, "https://example.com/"
        )
        self.assertFalse(page.indexable)
        self.assertTrue(page.is_spa_shell)

    def test_technical_and_readiness_with_list_schema(self):
        pages = [
            CrawledPage(
                url="https://example.com/",
                status_code=200,
                load_time_ms=120,
                title="Short",
                meta_description="",
                h1="",
                h1_count=0,
                word_count=20,
                images_total=2,
                images_missing_alt=1,
                schema_types=["Organization"],
                is_spa_shell=True,
                out_links=["https://example.com/broken"],
            ),
            CrawledPage(
                url="https://example.com/broken",
                status_code=404,
                load_time_ms=80,
                depth=1,
            ),
        ]
        _count_in_links(pages)
        self.assertEqual(pages[1].in_links, 1)

        issues, breakdown = analyze_technical(pages)
        checks = {i["check"] for i in issues}
        self.assertIn("broken_link", checks)
        self.assertIn("missing_meta", checks)
        self.assertIn("missing_h1", checks)
        self.assertIn("client_rendered_shell", checks)
        self.assertTrue(all(i.get("evidence") for i in issues))
        self.assertLess(breakdown["technical"], 100)

        readiness = analyse_readiness(
            origin="https://example.com",
            robots_text="User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n",
            robots_status=200,
            sitemap_text="",
            sitemap_status=404,
            llms_text="",
            llms_status=404,
            pages=pages,
        )
        signals = {s["key"]: s for s in readiness["signals"]}
        self.assertEqual(signals["answer_crawlers"]["status"], "pass")
        self.assertEqual(signals["sitemap"]["status"], "fail")
        # 404 page is excluded from fetchable HTML schema/rendering denominators -> 1/1 = 100%.
        self.assertEqual(signals["schema"]["status"], "pass")

        unfetchable_readiness = analyse_readiness(
            origin="https://example.com",
            robots_text="",
            robots_status=403,
            sitemap_text="",
            sitemap_status=403,
            llms_text="",
            llms_status=403,
            pages=[CrawledPage(url="https://example.com/", status_code=403)],
        )
        u_signals = {s["key"]: s for s in unfetchable_readiness["signals"]}
        self.assertEqual(u_signals["schema"]["status"], "warn")
        self.assertEqual(u_signals["rendering"]["status"], "warn")

        fixes = build_prioritized_fixes(issues, readiness, max_fixes=6)
        self.assertLessEqual(len(fixes), 6)
        self.assertEqual(fixes[0]["id"], "broken_link")
        self.assertTrue(any("https://example.com/broken" in e for e in fixes[0]["evidence"]))

    def test_run_audit_and_markdown_output(self):
        fake_pages = [
            CrawledPage(
                url="https://example.com",
                status_code=200,
                load_time_ms=95,
                title="Example",
                meta_description="",
                h1="Welcome",
                h1_count=1,
                word_count=120,
                schema_types=["Organization"],
            )
        ]
        fake_meta = {
            "origin": "https://example.com",
            "canonical_start_url": "https://example.com",
            "robots_status": 200,
            "robots_text": "User-agent: OAI-SearchBot\nDisallow: /\nUser-agent: *\nAllow: /\n",
            "robots_skipped": 0,
            "engine": "stdlib",
        }
        with (
            patch("rankace_core.fixes.crawl_site", return_value=(fake_pages, fake_meta)),
            patch("rankace_core.fixes.fetch_text", side_effect=[(404, ""), (404, "")]),
        ):
            report = run_audit("https://example.com", max_fixes=5)

        self.assertEqual(report["crawler"]["pages_checked"], 1)
        self.assertLessEqual(len(report["prioritized_fixes"]), 5)
        md = format_markdown_report(report)
        self.assertIn("Prioritized Fixes", md)
        self.assertIn("AI-Search Readiness", md)
        self.assertIn("https://example.com", md)

    def test_cli_blocks_localhost(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "audit.py"), "http://localhost:8000", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Blocked host", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
