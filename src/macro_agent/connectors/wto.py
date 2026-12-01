"""Built-in WTO (World Trade Organization) RSS & HTML fallback connector."""

from __future__ import annotations

from typing import Any

from .base import FetchOutcome, fetch_rss_or_html

WTO_PRIMARY_FEED = "https://www.wto.org/library/rss/latest_news_e.xml"
WTO_FALLBACK_HTML = "https://www.wto.org/english/news_e/news_e.htm"


def fetch_wto_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    feed_url = (site.get("feed_url") or WTO_PRIMARY_FEED).strip()
    html_url = (site.get("url") or WTO_FALLBACK_HTML).strip()
    if html_url == feed_url:
        html_url = WTO_FALLBACK_HTML
    return fetch_rss_or_html(
        site_name=site["name"],
        feed_url=feed_url,
        fallback_html_url=html_url,
        link_pattern=site.get("link_pattern") or "",
        etag=site.get("etag") or "",
        last_modified=site.get("last_modified") or "",
        limit=limit,
    )
