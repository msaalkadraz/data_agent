"""Built-in BIS (Bank for International Settlements) RSS connector."""

from __future__ import annotations

from typing import Any

from .base import DiscoveredCandidate, FetchOutcome, conditional_get, parse_rss_bytes

BIS_FEEDS = (
    "https://www.bis.org/doclist/bispapers.rss",
    "https://www.bis.org/doclist/cbspeeches.rss",
    "https://www.bis.org/doclist/wppubls.rss",
)


def fetch_bis_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    primary = (site.get("feed_url") or site.get("url") or BIS_FEEDS[0]).strip()
    feeds: list[str] = [primary]
    for f in BIS_FEEDS:
        if f not in feeds:
            feeds.append(f)

    collected: list[DiscoveredCandidate] = []
    seen_urls: set[str] = set()
    etag = site.get("etag") or ""
    last_modified = site.get("last_modified") or ""
    new_etag: str | None = etag
    new_lm: str | None = last_modified
    errors: list[str] = []

    for idx, feed_url in enumerate(feeds):
        if len(collected) >= limit:
            break
        try:
            code, body, headers, _ = conditional_get(
                feed_url,
                etag=etag if idx == 0 else "",
                last_modified=last_modified if idx == 0 else "",
            )
            if code == 304 and idx == 0:
                return FetchOutcome(status="not_modified", etag=etag, last_modified=last_modified)
            if idx == 0:
                new_etag = headers.get("etag", etag)
                new_lm = headers.get("last-modified", last_modified)
            parsed = parse_rss_bytes(body, source_name=site["name"], limit=limit)
            for item in parsed:
                if item.url in seen_urls:
                    continue
                seen_urls.add(item.url)
                collected.append(item)
                if len(collected) >= limit:
                    break
        except Exception as exc:
            errors.append(f"{feed_url}: {exc}")

    if collected:
        return FetchOutcome(status="ok", items=collected[:limit], etag=new_etag, last_modified=new_lm)
    if errors:
        return FetchOutcome(status="error", error="; ".join(errors))
    return FetchOutcome(status="ok", items=[], etag=new_etag, last_modified=new_lm)
