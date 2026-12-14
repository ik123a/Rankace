"""Robots-compliant BFS crawler with SSRF-safe redirects and stdlib fallback."""

import json
import logging
import time
import urllib.error
import urllib.request
import urllib.robotparser as robotparser
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

try:
    import httpx

    HTTPX_AVAILABLE = True
except Exception:
    HTTPX_AVAILABLE = False

try:
    from bs4 import BeautifulSoup

    BS4_AVAILABLE = True
except Exception:
    BS4_AVAILABLE = False

try:
    from scrapling.fetchers import Fetcher
    from scrapling.parser import Selector

    SCRAPLING_AVAILABLE = True
except Exception:
    SCRAPLING_AVAILABLE = False

from .validators import normalize_url, validate_url

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "RankaceBot/1.0 (+https://rankace.local/bot)"
STEALTH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
}

REDIRECT_CODES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5


@dataclass
class CrawledPage:
    url: str
    status_code: int = 0
    load_time_ms: int = 0
    title: str = ""
    meta_description: str = ""
    h1: str = ""
    h1_count: int = 0
    h2_list: list[str] = field(default_factory=list)
    canonical: str = ""
    word_count: int = 0
    images_total: int = 0
    images_missing_alt: int = 0
    internal_links: int = 0
    external_links: int = 0
    in_links: int = 0
    indexable: bool = True
    depth: int = 0
    content_text: str = ""
    out_links: list[str] = field(default_factory=list)
    schema_types: list[str] = field(default_factory=list)
    og_title: str = ""
    is_spa_shell: bool = False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _StdlibHTMLMetadataParser(HTMLParser):
    """Minimal HTML5-tolerant parser used when Scrapling and BeautifulSoup are absent."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title_parts: list[str] = []
        self.meta_description = ""
        self.og_title = ""
        self.canonical = ""
        self.robots_values: list[str] = []

        self._h1_depth = 0
        self._h1_parts: list[str] = []
        self.h1_list: list[str] = []
        self._aria_h1_depth = 0
        self._aria_h1_parts: list[str] = []
        self.aria_h1_list: list[str] = []

        self._h2_depth = 0
        self._h2_parts: list[str] = []
        self.h2_list: list[str] = []

        self._in_body = False
        self._skip_stack: list[str] = []
        self._body_parts: list[str] = []

        self._in_jsonld = False
        self._jsonld_parts: list[str] = []
        self.jsonld_blocks: list[str] = []

        self.images_total = 0
        self.images_missing_alt = 0
        self.hrefs: list[str] = []
        self.has_spa_mount = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            name = attr_map.get("name", "").strip().lower()
            prop = attr_map.get("property", "").strip().lower()
            content = attr_map.get("content", "").strip()
            if name == "description" and not self.meta_description:
                self.meta_description = content
            elif name == "robots" and content:
                self.robots_values.append(content)
            elif prop == "og:title" and not self.og_title:
                self.og_title = content
        elif tag == "link":
            rels = attr_map.get("rel", "").lower().split()
            if "canonical" in rels and not self.canonical:
                self.canonical = attr_map.get("href", "").strip()
        elif tag == "h1":
            self._h1_depth += 1
        elif tag == "h2":
            self._h2_depth += 1
        elif tag == "body":
            self._in_body = True
        elif tag == "script":
            stype = attr_map.get("type", "").strip().lower()
            if stype == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_parts = []
            self._skip_stack.append(tag)
        elif tag in ("style", "noscript", "svg"):
            self._skip_stack.append(tag)
        elif tag == "img":
            self.images_total += 1
            alt = attr_map.get("alt", "").strip()
            role = attr_map.get("role", "").strip().lower()
            aria_hidden = attr_map.get("aria-hidden", "").strip().lower()
            if not alt and role not in ("presentation", "none") and aria_hidden != "true":
                self.images_missing_alt += 1
        elif tag == "a" and "href" in attr_map:
            self.hrefs.append(attr_map["href"])

        if (
            attr_map.get("role", "").strip().lower() == "heading"
            and attr_map.get("aria-level", "").strip() == "1"
            and tag != "h1"
        ):
            self._aria_h1_depth += 1

        elem_id = attr_map.get("id", "").strip()
        if elem_id in ("__next", "root", "app") or "data-reactroot" in attr_map:
            self.has_spa_mount = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        elif tag == "h1" and self._h1_depth > 0:
            self._h1_depth -= 1
            if self._h1_depth == 0:
                text = " ".join("".join(self._h1_parts).split())
                if text:
                    self.h1_list.append(text)
                self._h1_parts = []
        elif tag == "h2" and self._h2_depth > 0:
            self._h2_depth -= 1
            if self._h2_depth == 0:
                text = " ".join("".join(self._h2_parts).split())
                if text:
                    self.h2_list.append(text)
                self._h2_parts = []
        elif tag == "body":
            self._in_body = False
        elif tag == "script":
            if self._in_jsonld:
                self.jsonld_blocks.append("".join(self._jsonld_parts))
                self._in_jsonld = False
                self._jsonld_parts = []
            if self._skip_stack and self._skip_stack[-1] == "script":
                self._skip_stack.pop()
        elif tag in ("style", "noscript", "svg"):
            if self._skip_stack and self._skip_stack[-1] == tag:
                self._skip_stack.pop()

        if self._aria_h1_depth > 0 and tag not in ("script", "style", "meta", "link", "img"):
            # Best-effort closure for non-void aria heading containers.
            if self._aria_h1_parts:
                text = " ".join("".join(self._aria_h1_parts).split())
                if text:
                    self.aria_h1_list.append(text)
                self._aria_h1_parts = []
            self._aria_h1_depth = 0

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self._in_jsonld:
            self._jsonld_parts.append(data)
        if self._h1_depth > 0:
            self._h1_parts.append(data)
        if self._aria_h1_depth > 0:
            self._aria_h1_parts.append(data)
        if self._h2_depth > 0:
            self._h2_parts.append(data)
        if self._in_body and not self._skip_stack:
            self._body_parts.append(data)


def _parse_schema_blocks(blocks: list[str]) -> list[str]:
    schema_types: list[str] = []
    for raw in blocks:
        try:
            data = json.loads(raw or "")
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and "@type" in item:
                t = item["@type"]
                if isinstance(t, list):
                    schema_types.extend(str(x) for x in t)
                else:
                    schema_types.append(str(t))
    return schema_types


def _extract_with_stdlib(
    html: str, url: str, status_code: int, elapsed_ms: int, depth: int, start_url: str
) -> CrawledPage:
    parser = _StdlibHTMLMetadataParser()
    parser.feed(html or "")
    parser.close()

    title = " ".join("".join(parser.title_parts).split())
    robots_directives = {
        d for v in parser.robots_values for d in v.lower().replace(",", " ").split()
    }
    indexable = not robots_directives.intersection({"noindex", "none"})

    if parser.h1_list:
        h1 = " ".join(parser.h1_list)
        h1_count = len(parser.h1_list)
    elif parser.aria_h1_list:
        h1 = " ".join(parser.aria_h1_list)
        h1_count = len(parser.aria_h1_list)
    else:
        h1 = ""
        h1_count = 0

    clean_text = " ".join(" ".join(parser._body_parts).split())
    word_count = len([w for w in clean_text.split() if w])
    is_spa_shell = word_count < 30 and parser.has_spa_mount

    start_host = urlparse(start_url).hostname
    out_links: list[str] = []
    internal = 0
    external = 0
    for href in parser.hrefs:
        norm = normalize_url(url, href)
        if norm and urlparse(norm).hostname == start_host:
            internal += 1
            out_links.append(norm)
        elif href.startswith("http"):
            external += 1

    return CrawledPage(
        url=url,
        status_code=status_code,
        load_time_ms=elapsed_ms,
        title=title,
        meta_description=parser.meta_description,
        h1=h1,
        h1_count=h1_count,
        h2_list=parser.h2_list[:20],
        canonical=parser.canonical,
        word_count=word_count,
        images_total=parser.images_total,
        images_missing_alt=parser.images_missing_alt,
        internal_links=internal,
        external_links=external,
        indexable=indexable,
        depth=depth,
        content_text=clean_text[:20000],
        out_links=list(dict.fromkeys(out_links))[:200],
        schema_types=_parse_schema_blocks(parser.jsonld_blocks),
        og_title=parser.og_title,
        is_spa_shell=is_spa_shell,
    )


def _extract_with_bs4(
    html: str, url: str, status_code: int, elapsed_ms: int, depth: int, start_url: str
) -> CrawledPage:
    bs_parser = "lxml"
    try:
        soup = BeautifulSoup(html or "", bs_parser)
    except Exception:
        bs_parser = "html.parser"
        soup = BeautifulSoup(html or "", bs_parser)

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    meta_desc = ""
    for m in soup.find_all("meta"):
        if (m.get("name") or "").strip().lower() == "description":
            meta_desc = (m.get("content") or "").strip()
            break

    canonical = ""
    for link in soup.find_all("link"):
        rel = [r.lower() for r in (link.get("rel") or [])]
        if "canonical" in rel:
            canonical = (link.get("href") or "").strip()
            break

    robots_directives: set[str] = set()
    for m in soup.find_all("meta"):
        if (m.get("name") or "").strip().lower() == "robots":
            content = (m.get("content") or "").lower().replace(",", " ")
            robots_directives.update(content.split())
    indexable = not robots_directives.intersection({"noindex", "none"})

    h1_els = soup.find_all("h1")
    h1 = " ".join(el.get_text(" ", strip=True) for el in h1_els if el.get_text(strip=True))
    h1_count = len(h1_els)
    if not h1:
        aria_h1s = soup.find_all(attrs={"role": "heading", "aria-level": "1"})
        if aria_h1s:
            h1 = " ".join(el.get_text(" ", strip=True) for el in aria_h1s if el.get_text(strip=True))
            h1_count = len(aria_h1s)
    if h1 and h1_count == 0:
        h1_count = 1

    h2_list = [h2.get_text(" ", strip=True) for h2 in soup.find_all("h2") if h2.get_text(strip=True)][:20]

    body_soup = BeautifulSoup(html or "", bs_parser)
    for tag in body_soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    body = body_soup.body or body_soup
    clean_text = " ".join(body.get_text(" ", strip=True).split())
    word_count = len([w for w in clean_text.split() if w])

    img_nodes = soup.find_all("img")
    missing_alt = 0
    for img in img_nodes:
        alt = (img.get("alt") or "").strip()
        role = img.get("role", "")
        aria_hidden = img.get("aria-hidden", "")
        if not alt and role not in ("presentation", "none") and aria_hidden != "true":
            missing_alt += 1

    jsonld_blocks = [s.string or "" for s in soup.find_all("script", attrs={"type": "application/ld+json"})]
    schema_types = _parse_schema_blocks(jsonld_blocks)

    og_title = ""
    for m in soup.find_all("meta"):
        if (m.get("property") or "").strip().lower() == "og:title":
            og_title = (m.get("content") or "").strip()
            break

    is_spa_shell = word_count < 30 and bool(soup.select("#__next, #root, #app, [data-reactroot]"))

    start_host = urlparse(start_url).hostname
    out_links: list[str] = []
    internal = 0
    external = 0
    for a in soup.find_all("a", href=True):
        href = a["href"]
        norm = normalize_url(url, href)
        if norm and urlparse(norm).hostname == start_host:
            internal += 1
            out_links.append(norm)
        elif href.startswith("http"):
            external += 1

    return CrawledPage(
        url=url,
        status_code=status_code,
        load_time_ms=elapsed_ms,
        title=title,
        meta_description=meta_desc,
        h1=h1,
        h1_count=h1_count,
        h2_list=h2_list,
        canonical=canonical,
        word_count=word_count,
        images_total=len(img_nodes),
        images_missing_alt=missing_alt,
        internal_links=internal,
        external_links=external,
        indexable=indexable,
        depth=depth,
        content_text=clean_text[:20000],
        out_links=list(dict.fromkeys(out_links))[:200],
        schema_types=schema_types,
        og_title=og_title,
        is_spa_shell=is_spa_shell,
    )


def extract_page_data(
    sel, url: str, status_code: int, elapsed_ms: int, depth: int, start_url: str
) -> CrawledPage:
    """Extract SEO signals using Scrapling Selector, BeautifulSoup, or stdlib HTMLParser."""
    if not hasattr(sel, "css") or not hasattr(sel, "xpath"):
        raw_html = sel if isinstance(sel, str) else (getattr(sel, "text", "") or "")
        if SCRAPLING_AVAILABLE:
            sel = Selector(raw_html)
        elif BS4_AVAILABLE:
            return _extract_with_bs4(raw_html, url, status_code, elapsed_ms, depth, start_url)
        else:
            return _extract_with_stdlib(raw_html, url, status_code, elapsed_ms, depth, start_url)

    title = (sel.css("title::text").get() or "").strip()
    meta_desc = (
        sel.css("meta[name='description']::attr(content)").get()
        or sel.css("meta[name='Description']::attr(content)").get()
        or sel.xpath(
            "//meta[translate(@name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='description']/@content"
        ).get()
        or ""
    ).strip()

    canonical = (
        sel.css("link[rel='canonical']::attr(href)").get()
        or sel.xpath(
            "//link[translate(@rel, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='canonical']/@href"
        ).get()
        or ""
    ).strip()

    robots_values = sel.xpath(
        "//meta[translate(@name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='robots']/@content"
    ).getall()
    robots_directives = {
        directive for value in robots_values for directive in value.lower().replace(",", " ").split()
    }
    indexable = not robots_directives.intersection({"noindex", "none"})

    h1_texts = [t.strip() for t in sel.xpath("//h1//text()").getall() if t.strip()]
    h1 = " ".join(h1_texts)
    h1_count = len(sel.xpath("//h1").getall())
    if not h1:
        aria_h1s = [
            t.strip()
            for t in sel.xpath("//*[@role='heading' and @aria-level='1']//text()").getall()
            if t.strip()
        ]
        if aria_h1s:
            h1 = " ".join(aria_h1s)
            h1_count = len(sel.xpath("//*[@role='heading' and @aria-level='1']").getall())
    if h1 and h1_count == 0:
        h1_count = 1

    h2_list = []
    for h2 in sel.css("h2"):
        sub_texts = [t.strip() for t in h2.xpath(".//text()").getall() if t.strip()]
        if sub_texts:
            h2_list.append(" ".join(sub_texts))
    h2_list = h2_list[:20]

    body_texts = sel.xpath(
        "//body//text()[not(ancestor::script) and not(ancestor::style) and not(ancestor::noscript) and not(ancestor::svg)]"
    ).getall()
    clean_text = " ".join(" ".join(body_texts).split())
    word_count = len([w for w in clean_text.split() if w])

    img_nodes = sel.css("img")
    images_total = len(img_nodes)
    missing_alt = 0
    for img in img_nodes:
        alt = (img.attrib.get("alt") or "").strip()
        role = img.attrib.get("role", "")
        aria_hidden = img.attrib.get("aria-hidden", "")
        if not alt and role not in ("presentation", "none") and aria_hidden != "true":
            missing_alt += 1

    schema_types = _parse_schema_blocks(sel.css("script[type='application/ld+json']::text").getall())

    og_title = (
        sel.css("meta[property='og:title']::attr(content)").get()
        or sel.css("meta[property='og:Title']::attr(content)").get()
        or ""
    ).strip()

    is_spa_shell = word_count < 30 and bool(sel.css("#__next, #root, #app, [data-reactroot]"))

    start_host = urlparse(start_url).hostname
    out_links = []
    internal = 0
    external = 0
    for href in sel.css("a[href]::attr(href)").getall():
        norm = normalize_url(url, href)
        if norm and urlparse(norm).hostname == start_host:
            internal += 1
            out_links.append(norm)
        elif href.startswith("http"):
            external += 1

    return CrawledPage(
        url=url,
        status_code=status_code,
        load_time_ms=elapsed_ms,
        title=title,
        meta_description=meta_desc,
        h1=h1,
        h1_count=h1_count,
        h2_list=h2_list,
        canonical=canonical,
        word_count=word_count,
        images_total=images_total,
        images_missing_alt=missing_alt,
        internal_links=internal,
        external_links=external,
        indexable=indexable,
        depth=depth,
        content_text=clean_text[:20000],
        out_links=list(dict.fromkeys(out_links))[:200],
        schema_types=schema_types,
        og_title=og_title,
        is_spa_shell=is_spa_shell,
    )


def _stdlib_get(url: str, timeout: int) -> tuple[str, int, str, str]:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(url, headers=STEALTH_HEADERS, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            ctype = resp.headers.get("Content-Type", "") or ""
            location = resp.headers.get("Location", "") or ""
            body = resp.read().decode("utf-8", errors="replace") if status not in REDIRECT_CODES else ""
            return body, status, ctype, location
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        location = exc.headers.get("Location", "") if exc.headers else ""
        body = ""
        if exc.code not in REDIRECT_CODES:
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
        return body, exc.code, ctype, location


def follow(url: str, timeout: int = 15):
    """GET `url`, resolving redirects one hop at a time with SSRF validation."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        validate_url(current)

        if SCRAPLING_AVAILABLE:
            try:
                resp = Fetcher.get(current, timeout=timeout, follow_redirects=False)
                status = resp.status
                ctype = resp.headers.get("content-type", "") or ""
                location = resp.headers.get("location") or ""
                if status in REDIRECT_CODES and location:
                    current = urljoin(current, location)
                    continue
                return resp, current, status, ctype
            except ValueError:
                raise
            except Exception as exc:
                logger.debug("Scrapling fetch failed for %s (%s), falling back...", current, exc)

        if HTTPX_AVAILABLE:
            with httpx.Client(headers=STEALTH_HEADERS, follow_redirects=False, timeout=timeout) as client:
                resp = client.get(current)
                ctype = resp.headers.get("content-type", "") or ""
                if resp.status_code in REDIRECT_CODES and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                return resp, current, resp.status_code, ctype

        body, status, ctype, location = _stdlib_get(current, timeout=timeout)
        if status in REDIRECT_CODES and location:
            current = urljoin(current, location)
            continue
        return body, current, status, ctype

    logger.warning("Redirect limit reached for %s", url)
    return None, current, 0, ""


def _fetch_url_with_final(url: str, timeout: int = 15):
    t0 = time.time()
    try:
        resp, final_url, status, ctype = follow(url, timeout=timeout)
    except ValueError as exc:
        logger.warning("Blocked fetch for %s: %s", url, exc)
        return None, url, 0, int((time.time() - t0) * 1000), ""
    except Exception as exc:
        logger.warning("HTTP fetch failed for %s: %s", url, exc)
        return None, url, 0, int((time.time() - t0) * 1000), ""

    elapsed = int((time.time() - t0) * 1000)
    if resp is None:
        return None, final_url, status, elapsed, ctype
    if "html" not in ctype.lower() and status == 200:
        return None, final_url, status, elapsed, ctype
    return resp, final_url, status, elapsed, ctype


def fetch_text(url: str, timeout: int = 8) -> tuple[int, str]:
    """Fetch a plain-text resource (robots.txt, sitemap.xml, llms.txt)."""
    try:
        resp, _final, status, _ctype = follow(url, timeout=timeout)
    except ValueError as exc:
        logger.info("Blocked text fetch for %s: %s", url, exc)
        return 0, ""
    except Exception as exc:
        logger.warning("Text fetch failed for %s: %s", url, exc)
        return 0, ""

    if resp is None:
        return status, ""
    text = resp if isinstance(resp, str) else (getattr(resp, "text", "") or "")
    return status, text[:200_000]


def _parse_robots(robots_text: str, robots_status: int) -> robotparser.RobotFileParser | None:
    if robots_status != 200 or not robots_text.strip():
        return None
    rp = robotparser.RobotFileParser()
    rp.parse(robots_text.splitlines())
    return rp


def crawl_site(
    start_url: str,
    *,
    max_pages: int = 15,
    max_depth: int = 2,
    timeout_seconds: int = 12,
    respect_robots: bool = True,
    delay_seconds: float = 0.3,
    user_agent: str = DEFAULT_USER_AGENT,
) -> tuple[list[CrawledPage], dict]:
    """Crawl `start_url` respecting robots.txt and returning `(pages, crawl_meta)`."""
    validated_start = validate_url(start_url)
    parsed_start = urlparse(validated_start)
    origin = f"{parsed_start.scheme}://{parsed_start.netloc}"

    robots_status, robots_text = fetch_text(f"{origin}/robots.txt", timeout=min(timeout_seconds, 10))
    rp = _parse_robots(robots_text, robots_status) if respect_robots else None

    visited: set[str] = set()
    queue: list[tuple[str, int]] = [(validated_start, 0)]
    results: list[CrawledPage] = []
    canonical_start = validated_start
    robots_skipped = 0

    while queue and len(results) < max_pages:
        url, depth = queue.pop(0)
        key = url.rstrip("/").lower()
        if key in visited or depth > max_depth:
            continue
        visited.add(key)

        if rp is not None:
            try:
                if not rp.can_fetch(user_agent, url):
                    robots_skipped += 1
                    continue
            except Exception:
                pass

        sel, final_url, status_code, elapsed, ctype = _fetch_url_with_final(
            url, timeout=timeout_seconds
        )

        # If the root URL redirects (e.g. apex -> www), align canonical origin for same-host link discovery.
        if depth == 0 and final_url and status_code and status_code < 400:
            canonical_start = final_url
            fp = urlparse(final_url)
            new_origin = f"{fp.scheme}://{fp.netloc}"
            if new_origin != origin:
                origin = new_origin
                robots_status, robots_text = fetch_text(
                    f"{origin}/robots.txt", timeout=min(timeout_seconds, 10)
                )
                rp = _parse_robots(robots_text, robots_status) if respect_robots else None

        if sel is None:
            if status_code != 0 and "html" not in ctype.lower():
                continue
            results.append(
                CrawledPage(url=final_url, status_code=status_code, load_time_ms=elapsed, depth=depth)
            )
            continue

        try:
            visited.add(final_url.rstrip("/").lower())
            page = extract_page_data(sel, final_url, status_code, elapsed, depth, canonical_start)
            results.append(page)

            for link in page.out_links:
                nkey = link.rstrip("/").lower()
                if nkey not in visited and len(results) + len(queue) < max_pages * 2:
                    queue.append((link, depth + 1))
        except Exception as err:
            logger.error("Error parsing page %s: %s", url, err)
            results.append(
                CrawledPage(url=url, status_code=status_code, load_time_ms=elapsed, depth=depth)
            )

        if status_code in (429, 503):
            time.sleep(2.0)
        elif delay_seconds and queue and len(results) < max_pages:
            time.sleep(delay_seconds)

    _count_in_links(results)
    meta = {
        "origin": origin,
        "canonical_start_url": canonical_start,
        "robots_status": robots_status,
        "robots_text": robots_text,
        "robots_skipped": robots_skipped,
        "engine": (
            "scrapling"
            if SCRAPLING_AVAILABLE
            else ("httpx+bs4" if (HTTPX_AVAILABLE and BS4_AVAILABLE) else "stdlib")
        ),
    }
    return results, meta


def _count_in_links(pages: list[CrawledPage]) -> None:
    """Fill `in_links` for every crawled page from the discovered link graph."""
    counts: Counter[str] = Counter()
    for page in pages:
        for link in set(page.out_links):
            counts[link.rstrip("/").lower()] += 1
    for page in pages:
        page.in_links = counts.get(page.url.rstrip("/").lower(), 0)
