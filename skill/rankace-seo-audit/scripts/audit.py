"""CLI entry point for the RankAce SEO & AI-Search Readiness skill."""

import argparse
import json
import sys
from pathlib import Path

# Ensure bundled rankace_core resolves regardless of current working directory.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from rankace_core.fixes import format_markdown_report, run_audit  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run RankAce technical SEO and AI-search readiness audit on a URL."
    )
    parser.add_argument("url", help="Target website URL (e.g. https://example.com)")
    parser.add_argument(
        "--max-pages",
        type=int,
        default=15,
        help="Maximum same-host HTML pages to crawl (default: 15)",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=2,
        help="Maximum BFS link depth from the starting URL (default: 2)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="Per-request timeout in seconds (default: 12)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.3,
        help="Delay between page fetches in seconds (default: 0.3)",
    )
    parser.add_argument(
        "--max-fixes",
        type=int,
        default=8,
        help="Maximum prioritized fixes to return (default: 8)",
    )
    parser.add_argument(
        "--no-robots",
        action="store_true",
        help="Ignore robots.txt Disallow rules during the crawl",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full structured JSON instead of Markdown",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_audit(
            args.url,
            max_pages=max(1, args.max_pages),
            max_depth=max(0, args.max_depth),
            timeout_seconds=max(1, args.timeout),
            respect_robots=not args.no_robots,
            delay_seconds=max(0.0, args.delay),
            max_fixes=max(1, args.max_fixes),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Audit failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_markdown_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
