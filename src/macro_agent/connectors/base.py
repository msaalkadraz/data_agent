"""Shared HTTP fetchers (ETag/Last-Modified), RSS/Atom, Sitemap, and HTML link parsers."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

import defusedxml.ElementTree as DET
import feedparser
import httpx
from bs4 import BeautifulSoup

from macro_agent.security.sandbox import SecurityBoundaryError, validate_public_url

USER_AGENT = "MacroReportAgent/0.1 (+financial-watcher)"
MAX_HTTP_BYTES = 15 * 1024 * 1024
MAX_REDIRECTS = 5


@dataclass
class DiscoveredCandidate:
    external_id: str
    url: str
    title: str
    summary: str = ""
    published_at: str = ""
    pdf_url: str = ""
    source_name: str = ""


@dataclass
class FetchOutcome:
    status: str  # "ok", "not_modified", "error"
    items: list[DiscoveredCandidate] = field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    error: str = ""


def make_external_id(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


def conditional_get(
    url: str,
    *,
    etag: str = "",
    last_modified: str = "",
    timeout_seconds: float = 20.0,
    max_bytes: int = MAX_HTTP_BYTES,
) -> tuple[int, bytes, dict[str, str], str]:
    current_url = validate_public_url(url)
    headers: dict[str, str] = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    with httpx.Client(timeout=timeout_seconds, follow_redirects=False, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current_url) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        break
                    next_url = urljoin(str(resp.url), location)
                    current_url = validate_public_url(next_url)
                    continue
                if resp.status_code == 304:
                    return 304, b"", resp_headers, str(resp.url)
                resp.raise_for_status()
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        raise SecurityBoundaryError(
                            f"HTTP response exceeded maximum allowed size ({max_bytes} bytes)."
                        )
                    chunks.append(chunk)
                return resp.status_code, b"".join(chunks), resp_headers, str(resp.url)

    raise SecurityBoundaryError("Too many HTTP redirects.")


def _is_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


def normalize_pub_date(raw: str) -> str:
    """Normalize ISO, YYYY-MM, or RFC 2822 date strings into 'YYYY-MM-DD' for consistent sorting."""
    text = (raw or "").strip()
    if not text:
        return ""
    m_iso = re.match(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", text)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3) or 1)
        return f"{y:04d}-{m:02d}-{d:02d}"
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(text)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return text[:10]


def parse_rss_bytes(raw_bytes: bytes, source_name: str, limit: int = 20) -> list[DiscoveredCandidate]:
    parsed = feedparser.parse(raw_bytes)
    items: list[DiscoveredCandidate] = []
    for entry in (parsed.entries or [])[:limit]:
        link = str(entry.get("link") or "").strip()
        title = re.sub(r"\s+", " ", str(entry.get("title") or "")).strip()
        if not link or not title or not _is_http_url(link):
            continue
        summary_raw = str(entry.get("summary") or entry.get("description") or "")
        summary = BeautifulSoup(summary_raw, "lxml").get_text(" ", strip=True)[:600]
        published = normalize_pub_date(str(entry.get("published") or entry.get("updated") or ""))
        pdf_url = ""
        for enc in entry.get("enclosures", []) or []:
            href = str(enc.get("href") or "").strip()
            if ".pdf" in href.lower() and _is_http_url(href):
                pdf_url = href
                break
        if not pdf_url and ".pdf" in link.lower():
            pdf_url = link
        items.append(
            DiscoveredCandidate(
                external_id=str(entry.get("id") or make_external_id(link)),
                url=link,
                title=title,
                summary=summary,
                published_at=published,
                pdf_url=pdf_url,
                source_name=source_name,
            )
        )
    return items


def parse_sitemap_bytes(
    raw_bytes: bytes,
    source_name: str,
    link_pattern: str = "",
    limit: int = 20,
    *,
    follow_index: bool = True,
    _depth: int = 0,
) -> list[DiscoveredCandidate]:
    root = DET.fromstring(raw_bytes)
    pattern = re.compile(link_pattern, re.IGNORECASE) if link_pattern else None
    items: list[DiscoveredCandidate] = []
    root_tag = root.tag.lower()

    if root_tag.endswith("sitemapindex") and follow_index and _depth < 1:
        child_urls: list[str] = []
        for loc in root.iter():
            if loc.tag.lower().endswith("loc") and loc.text:
                child_urls.append(loc.text.strip())
        for child_url in child_urls[:5]:
            if len(items) >= limit:
                break
            try:
                code, child_bytes, _, _ = conditional_get(child_url, timeout_seconds=15.0)
                if code == 200 and child_bytes:
                    sub_items = parse_sitemap_bytes(
                        child_bytes,
                        source_name=source_name,
                        link_pattern=link_pattern,
                        limit=limit - len(items),
                        follow_index=False,
                        _depth=_depth + 1,
                    )
                    items.extend(sub_items)
            except Exception:
                continue
        return items[:limit]

    for loc in root.iter():
        if not loc.tag.lower().endswith("loc"):
            continue
        url = (loc.text or "").strip()
        if not url or not _is_http_url(url):
            continue
        if pattern and not pattern.search(url):
            continue
        slug_title = urlparse(url).path.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ").strip()
        title = slug_title.title() if slug_title else url
        items.append(
            DiscoveredCandidate(
                external_id=make_external_id(url),
                url=url,
                title=title[:160],
                pdf_url=url if url.lower().endswith(".pdf") else "",
                source_name=source_name,
            )
        )
        if len(items) >= limit:
            break
    return items


def _same_or_subdomain(link_host: str | None, base_host: str | None) -> bool:
    lh = (link_host or "").strip().lower().rstrip(".")
    bh = (base_host or "").strip().lower().rstrip(".")
    if not lh or not bh:
        return False
    root = bh.removeprefix("www.")
    lh_clean = lh.removeprefix("www.")
    return lh_clean == root or lh_clean.endswith("." + root)


def parse_html_links(
    html_bytes: bytes,
    base_url: str,
    source_name: str,
    link_pattern: str = "",
    limit: int = 20,
) -> list[DiscoveredCandidate]:
    html_text = html_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html_text, "lxml")
    for chrome in soup(["nav", "header", "footer", "aside", "script", "style", "noscript"]):
        chrome.decompose()
    pattern = re.compile(link_pattern, re.IGNORECASE) if link_pattern else None
    base_host = urlparse(base_url).hostname

    seen_urls: set[str] = set()
    items: list[DiscoveredCandidate] = []

    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in {"http", "https"}:
            continue
        if abs_url in seen_urls or abs_url.rstrip("/") == base_url.rstrip("/"):
            continue

        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        is_pdf = parsed.path.lower().endswith(".pdf")
        if pattern:
            if not pattern.search(abs_url):
                continue
        else:
            # Default heuristic: meaningful publication/article/PDF links on the same domain or subdomain
            same_host = _same_or_subdomain(parsed.hostname, base_host)
            looks_like_pub = is_pdf or any(
                seg in parsed.path.lower()
                for seg in ("/publ", "/paper", "/report", "/news", "/press", "/speech", "/policy", "/research", "/insight", "/bulletin", "/202")
            )
            if not (same_host and (looks_like_pub or len(title) >= 24)):
                continue

        if len(title) < 8 and not is_pdf:
            continue
        if len(title) < 4:
            title = parsed.path.split("/")[-1] or abs_url

        seen_urls.add(abs_url)
        items.append(
            DiscoveredCandidate(
                external_id=make_external_id(abs_url),
                url=abs_url,
                title=title[:180],
                pdf_url=abs_url if is_pdf else "",
                source_name=source_name,
            )
        )
        if len(items) >= limit:
            break

    return items


def fetch_rss_or_html(
    *,
    site_name: str,
    feed_url: str,
    fallback_html_url: str,
    link_pattern: str = "",
    etag: str = "",
    last_modified: str = "",
    limit: int = 20,
) -> FetchOutcome:
    """Unified conditional-GET pipeline: RSS/Atom primary, HTML publication links fallback."""
    primary_target = (feed_url or "").strip()
    html_target = (fallback_html_url or "").strip()
    primary_err: Exception | None = None

    if primary_target:
        try:
            status_code, body, headers, final_url = conditional_get(
                primary_target,
                etag=etag,
                last_modified=last_modified,
            )
            if status_code == 304:
                return FetchOutcome(status="not_modified", etag=etag, last_modified=last_modified)

            new_etag = headers.get("etag", etag)
            new_lm = headers.get("last-modified", last_modified)
            lower_ct = headers.get("content-type", "").lower()

            if "xml" in lower_ct or "rss" in lower_ct or "atom" in lower_ct or body.lstrip().startswith(b"<"):
                rss_items = parse_rss_bytes(body, source_name=site_name, limit=limit)
                if rss_items:
                    return FetchOutcome(status="ok", items=rss_items, etag=new_etag, last_modified=new_lm)

            # Primary URL itself was HTML (or empty RSS) and matches fallback
            if not html_target or html_target == primary_target:
                html_items = parse_html_links(
                    body,
                    base_url=final_url,
                    source_name=site_name,
                    link_pattern=link_pattern,
                    limit=limit,
                )
                return FetchOutcome(status="ok", items=html_items, etag=new_etag, last_modified=new_lm)
        except Exception as exc:
            primary_err = exc

    if html_target and html_target != primary_target:
        try:
            # Do NOT reuse feed ETag/Last-Modified when falling back to HTML page
            use_etag = "" if primary_target else etag
            use_lm = "" if primary_target else last_modified
            status_code, body, headers, final_url = conditional_get(
                html_target,
                etag=use_etag,
                last_modified=use_lm,
            )
            if status_code == 304:
                return FetchOutcome(status="not_modified", etag=use_etag, last_modified=use_lm)
            html_items = parse_html_links(
                body,
                base_url=final_url,
                source_name=site_name,
                link_pattern=link_pattern,
                limit=limit,
            )
            return FetchOutcome(
                status="ok",
                items=html_items,
                etag=headers.get("etag", ""),
                last_modified=headers.get("last-modified", ""),
            )
        except Exception as html_exc:
            msg = f"Primary feed error: {primary_err}; Fallback HTML error: {html_exc}" if primary_err else str(html_exc)
            return FetchOutcome(status="error", error=msg)

    if primary_err is not None:
        return FetchOutcome(status="error", error=str(primary_err))
    return FetchOutcome(status="error", error="No feed_url or fallback_html_url configured.")


def parse_crossref_items(
    raw_bytes: bytes,
    source_name: str,
    *,
    limit: int = 20,
    skip_boilerplate: bool = False,
) -> list[DiscoveredCandidate]:
    """Parse Crossref `/works` JSON payload into DiscoveredCandidate objects."""
    import json

    boilerplate_titles = {
        "foreword",
        "preface",
        "acknowledgements",
        "acknowledgments",
        "explanatory notes",
        "note",
        "abbreviations",
        "contents",
        "table of contents",
        "front matter",
        "back matter",
    }
    payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    raw_items = (payload.get("message") or {}).get("items") or []
    items: list[DiscoveredCandidate] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        titles = it.get("title") or []
        raw_title = titles[0] if isinstance(titles, list) and titles else str(titles or "")
        title = re.sub(r"\s+", " ", html.unescape(str(raw_title))).strip()
        if not title:
            continue
        if skip_boilerplate and title.lower() in boilerplate_titles:
            continue

        link = str(it.get("URL") or "").strip()
        doi = str(it.get("DOI") or "").strip()
        if not link and doi:
            link = f"https://doi.org/{doi}"
        if not link or not _is_http_url(link):
            continue

        pdf_url = ""
        for lnk in it.get("link") or []:
            if isinstance(lnk, dict):
                ct = str(lnk.get("content-type") or "").lower()
                u = str(lnk.get("URL") or "").strip()
                if u and _is_http_url(u) and ("pdf" in ct or u.lower().endswith(".pdf")):
                    pdf_url = u
                    break

        pub_date = ""
        for key in ("published", "published-online", "published-print", "issued", "created"):
            parts = ((it.get(key) or {}).get("date-parts") or [[]])[0]
            if parts:
                pub_date = "-".join(f"{int(p):02d}" if idx > 0 else str(int(p)) for idx, p in enumerate(parts[:3]))
                break

        container = it.get("container-title") or []
        series = html.unescape(str(container[0])) if isinstance(container, list) and container else ""
        abs_raw = str(it.get("abstract") or "")
        abs_clean = BeautifulSoup(abs_raw, "lxml").get_text(" ", strip=True) if abs_raw else ""
        summary = f"{series} — {abs_clean}".strip(" —") if (series or abs_clean) else ""

        items.append(
            DiscoveredCandidate(
                external_id=doi or make_external_id(link),
                url=link,
                title=title[:180],
                summary=summary[:600],
                published_at=normalize_pub_date(pub_date),
                pdf_url=pdf_url,
                source_name=source_name,
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_crossref_recent(
    site: dict[str, Any],
    *,
    prefix: str,
    extra_filter: str = "",
    query_param: str = "",
    limit: int = 20,
    skip_boilerplate: bool = False,
) -> FetchOutcome:
    """Fetch recent publications from Crossref starting in the current calendar year."""
    from datetime import date

    this_year = date.today().year
    rows = min(max(limit, 10), 40)
    base_filter = f"prefix:{prefix}"
    if extra_filter:
        base_filter = f"{base_filter},{extra_filter}"

    def _build_url(from_year: int) -> str:
        url = (
            f"https://api.crossref.org/works?filter={base_filter},from-pub-date:{from_year}-01-01"
            f"&sort=published&order=desc&rows={rows}"
        )
        if query_param:
            url += f"&{query_param}"
        return url

    try:
        api_url = _build_url(this_year)
        code, body, headers, _ = conditional_get(
            api_url,
            etag=site.get("etag") or "",
            last_modified=site.get("last_modified") or "",
            timeout_seconds=20.0,
        )
        if code == 304:
            return FetchOutcome(
                status="not_modified",
                etag=site.get("etag"),
                last_modified=site.get("last_modified"),
            )
        items = parse_crossref_items(
            body,
            source_name=site["name"],
            limit=limit,
            skip_boilerplate=skip_boilerplate,
        )
        if not items:
            # Fallback to previous year only if current year has no published items yet (e.g. Jan 1)
            code2, body2, headers2, _ = conditional_get(_build_url(this_year - 1), timeout_seconds=20.0)
            if code2 == 200:
                items = parse_crossref_items(
                    body2,
                    source_name=site["name"],
                    limit=limit,
                    skip_boilerplate=skip_boilerplate,
                )
                headers = headers2

        return FetchOutcome(
            status="ok",
            items=items,
            etag=headers.get("etag", site.get("etag")),
            last_modified=headers.get("last-modified", site.get("last_modified")),
        )
    except Exception as exc:
        return FetchOutcome(status="error", error=str(exc))
