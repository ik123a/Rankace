---
name: "RankAce SEO & AI-Readiness Audit"
description: "Audit any public website URL locally for technical SEO issues, AI-search readiness (robots.txt answer crawlers, sitemap.xml, llms.txt, JSON-LD, SSR), and return a short prioritized fix list with page-level evidence. Use when asked to audit a URL, check SEO health, debug crawlability or indexing, or evaluate AI-search visibility."
---

# RankAce SEO & AI-Readiness Audit

Run RankAce's standalone Python crawler and analyzer locally on any public URL to produce:
1. **Prioritized fix list** with concrete **evidence from the pages checked**.
2. **Technical SEO findings** (status codes, titles, meta descriptions, H1/H2 structure, canonicals, `noindex`, image alt text, thin content, HTTPS, duplicates, SPA shell detection, JSON-LD, Open Graph).
3. **AI-Search Readiness report** (explicit `robots.txt` policy separating answer-index crawlers like `OAI-SearchBot`/`ClaudeBot`/`PerplexityBot` from training crawlers like `GPTBot`, plus `sitemap.xml`, `llms.txt`, JSON-LD schema coverage, server-rendered HTML vs client-only shells, and HTTPS).

No RankAce dashboard, hosted server, or external API key is required.

---

## Local Requirements (Runs on Buyer's Machine)

- **Python:** Python 3.10 or newer.
- **Dependencies:** Runs out of the box using only the Python standard library (`urllib.request`, `html.parser`, `urllib.robotparser`, `json`).
  - *Optional (faster/stricter parsing):* Install `requirements.txt` (`httpx`, `beautifulsoup4`, `lxml`), or `scrapling` if you want stealth browser-header fetching and C-backed CSS/XPath parsing.
- **Network access:** Makes direct outbound HTTP/HTTPS `GET` requests from the user's machine to the target URL (`robots.txt`, `sitemap.xml`, `llms.txt`, and same-host HTML pages).
- **Built-in safety & crawl limits:**
  - SSRF protection blocks `localhost`, `.local`, `.internal`, and private/loopback IP addresses.
  - Respects `robots.txt` `Disallow` rules by default (`--no-robots` overrides if authorized).
  - Defaults to a fast pilot crawl (`--max-pages 15 --max-depth 2 --delay 0.3`).

---

## How to Run the Audit

Resolve paths relative to the directory containing this `SKILL.md` file.

### Quick Start (JSON for agent formatting)

```bash
python scripts/audit.py "https://example.com" --json
```

### Markdown Output (human-readable directly)

```bash
python scripts/audit.py "https://example.com"
```

### Optional Flags

| Flag | Default | Purpose |
|------|---------|---------|
| `--max-pages N` | `15` | Maximum same-host HTML pages to crawl |
| `--max-depth N` | `2` | Maximum BFS link depth from the start URL |
| `--max-fixes N` | `8` | Maximum prioritized fixes to include |
| `--timeout SEC` | `12` | Per-request timeout in seconds |
| `--delay SEC` | `0.3` | Polite delay between page fetches |
| `--no-robots` | off | Ignore `robots.txt` `Disallow` rules (use only with permission) |
| `--json` | off | Output full structured JSON |

### Optional Dependency Install

If `httpx`, `beautifulsoup4`, and `lxml` are desired in an isolated environment:

```bash
python -m venv .venv
# Linux/macOS: .venv/bin/pip install -r requirements.txt
# Windows:     .venv\Scripts\pip install -r requirements.txt
```

---

## How to Present Results to the User

After running `scripts/audit.py "<URL>" --json`, return a concise, actionable report with **only facts observed in the script output**:

1. **Snapshot:** State the audited URL, Technical SEO score (`/100`), AI-Search Readiness score (`/100`), and number of pages checked.
2. **Top Prioritized Fixes (Short List):** List the `prioritized_fixes` in priority order (`critical` -> `high` -> `medium` -> `low`). For **every** fix, include:
   - What to fix (`action`) and why it matters (`why`).
   - Exact **evidence** from the checked pages (the specific URLs and measured values from `evidence`).
3. **AI-Search Readiness Summary:** Highlight any `warn` or `fail` signals from `ai_readiness.signals` (especially answer-engine `robots.txt` access vs. training crawlers, `sitemap.xml`, `llms.txt`, schema coverage, and client-rendered SPA shells).
4. **Pages Checked:** Briefly note any anomalous pages (e.g., 4xx/5xx, `noindex`, slow response, or SPA shell) from `pages_checked`.

---

## Troubleshooting

- **`Error: Blocked host` or `SSRF blocked`:** The analyzer intentionally blocks `localhost`, `.local`, `.internal`, and private IP ranges. Audit a publicly reachable URL instead.
- **0 or 1 page crawled:** The site may block crawlers via `robots.txt` (`crawler.robots_skipped > 0`), render links only via client-side JavaScript (`is_spa_shell: true`), or reject default requests. Note the exact HTTP status / `robots.txt` policy reported in the output rather than guessing.
- **Want `httpx`/`lxml` speed:** Run using a venv with `requirements.txt` installed; the script automatically detects and uses `scrapling`, `httpx+bs4`, or the built-in `stdlib` engine.
