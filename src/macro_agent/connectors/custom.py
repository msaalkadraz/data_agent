"""Custom RSS/Atom, Sitemap XML, and HTML Link/PDF watcher connector."""

from __future__ import annotations

from typing import Any

from .base import FetchOutcome, conditional_get, fetch_rss_or_html, parse_html_links, parse_sitemap_bytes


def fetch_custom_or_feed_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    watcher_type = str(site.get("watcher_type") or "custom_html").lower()
    if watcher_type == "custom_sitemap":
        try:
            target = site.get("feed_url") or site["url"]
            code, body, headers, _ = conditional_get(
                target,
                etag=site.get("etag") or "",
                last_modified=site.get("last_modified") or "",
            )
            if code == 304:
                return FetchOutcome(
                    status="not_modified",
                    etag=site.get("etag"),
                    last_modified=site.get("last_modified"),
                )
            items = parse_sitemap_bytes(
                body,
                source_name=site["name"],
                link_pattern=site.get("link_pattern") or "",
                limit=limit,
            )
            return FetchOutcome(
                status="ok",
                items=items,
                etag=headers.get("etag", site.get("etag")),
                last_modified=headers.get("last-modified", site.get("last_modified")),
            )
        except Exception as exc:
            return FetchOutcome(status="error", error=str(exc))

    if watcher_type == "custom_rss":
        return fetch_rss_or_html(
            site_name=site["name"],
            feed_url=site.get("feed_url") or site["url"],
            fallback_html_url=site["url"],
            link_pattern=site.get("link_pattern") or "",
            etag=site.get("etag") or "",
            last_modified=site.get("last_modified") or "",
            limit=limit,
        )

    if watcher_type == "custom_html":
        try:
            code, body, headers, final_url = conditional_get(
                site["url"],
                etag=site.get("etag") or "",
                last_modified=site.get("last_modified") or "",
            )
            if code == 304:
                return FetchOutcome(
                    status="not_modified",
                    etag=site.get("etag"),
                    last_modified=site.get("last_modified"),
                )
            items = parse_html_links(
                body,
                base_url=final_url,
                source_name=site["name"],
                link_pattern=site.get("link_pattern") or "",
                limit=limit,
            )
            return FetchOutcome(
                status="ok",
                items=items,
                etag=headers.get("etag", site.get("etag")),
                last_modified=headers.get("last-modified", site.get("last_modified")),
            )
        except Exception as exc:
            return FetchOutcome(status="error", error=str(exc))

    return fetch_rss_or_html(
        site_name=site["name"],
        feed_url=site.get("feed_url") or "",
        fallback_html_url=site["url"],
        link_pattern=site.get("link_pattern") or "",
        etag=site.get("etag") or "",
        last_modified=site.get("last_modified") or "",
        limit=limit,
    )
