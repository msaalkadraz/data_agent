"""Built-in UNCTAD connector fetching current-year monographs and substantive publications."""

from __future__ import annotations

from typing import Any

from .base import FetchOutcome, fetch_crossref_recent, fetch_rss_or_html


def fetch_unctad_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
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

    # First fetch current-year flagship UNCTAD monographs (e.g. World Investment Report 2026)
    res = fetch_crossref_recent(
        site,
        prefix="10.18356",
        extra_filter="type:monograph",
        query_param="query.bibliographic=UNCTAD",
        limit=limit,
        skip_boilerplate=True,
    )
    if res.status == "ok" and len(res.items) < limit:
        # Supplement strictly from current-year non-boilerplate UNCTAD reports/chapters
        more = fetch_crossref_recent(
            site,
            prefix="10.18356",
            query_param="query.bibliographic=UNCTAD",
            limit=limit,
            skip_boilerplate=True,
        )
        if more.status == "ok":
            seen = {it.url for it in res.items}
            for item in more.items:
                if item.url not in seen:
                    res.items.append(item)
                    seen.add(item.url)
                if len(res.items) >= limit:
                    break
    return res
