"""Built-in IMF (International Monetary Fund) connector with current-year Crossref DOI resilience."""

from __future__ import annotations

from typing import Any

from .base import FetchOutcome, fetch_crossref_recent, fetch_rss_or_html


def fetch_imf_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    feed_url = (site.get("feed_url") or "").strip()
    html_url = (site.get("url") or "").strip()

    if feed_url or (html_url and "api.crossref.org" not in html_url):
        primary_outcome = fetch_rss_or_html(
            site_name=site["name"],
            feed_url=feed_url,
            fallback_html_url=html_url,
            link_pattern=site.get("link_pattern") or "",
            etag=site.get("etag") or "",
            last_modified=site.get("last_modified") or "",
            limit=limit,
        )
        if primary_outcome.status == "not_modified":
            return primary_outcome
        if primary_outcome.status == "ok" and primary_outcome.items:
            return primary_outcome

    return fetch_crossref_recent(site, prefix="10.5089", limit=limit)
