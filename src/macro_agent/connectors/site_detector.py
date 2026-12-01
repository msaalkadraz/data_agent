"""Smart Website Detector for onboarding any new financial website from the GUI."""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from macro_agent.security.sandbox import validate_public_url

from .base import (
    DiscoveredCandidate,
    conditional_get,
    parse_html_links,
    parse_rss_bytes,
    parse_sitemap_bytes,
)


def _candidate_to_dict(item: DiscoveredCandidate) -> dict[str, Any]:
    return {
        "external_id": item.external_id,
        "url": item.url,
        "title": item.title,
        "summary": item.summary,
        "published_at": item.published_at,
        "pdf_url": item.pdf_url,
    }


def detect_website_source(url: str, *, custom_link_pattern: str = "", limit: int = 8) -> dict[str, Any]:
    """Inspect any public website URL and auto-detect RSS, Atom, Sitemap, or HTML Link Watcher."""
    safe_url = validate_public_url(url)
    parsed = urlparse(safe_url)
    host = parsed.netloc
    suggested_name = host.removeprefix("www.").split(".")[0].upper()

    status_code, body, headers, final_url = conditional_get(safe_url, timeout_seconds=18.0)
    content_type = headers.get("content-type", "").lower()

    # 1) Direct RSS/Atom feed
    if "rss" in content_type or "atom" in content_type or safe_url.lower().endswith((".rss", ".atom")):
        rss_items = parse_rss_bytes(body, source_name=suggested_name, limit=limit)
        if rss_items:
            return {
                "ok": True,
                "url": final_url,
                "suggested_name": suggested_name,
                "watcher_type": "custom_rss",
                "feed_url": final_url,
                "link_pattern": custom_link_pattern,
                "sample_items": [_candidate_to_dict(i) for i in rss_items],
                "detection_note": "Doğrudan RSS/Atom akışı tespit edildi.",
            }

    # 2) Direct Sitemap XML
    if "xml" in content_type or safe_url.lower().endswith("sitemap.xml"):
        rss_try = parse_rss_bytes(body, source_name=suggested_name, limit=limit)
        if rss_try:
            return {
                "ok": True,
                "url": final_url,
                "suggested_name": suggested_name,
                "watcher_type": "custom_rss",
                "feed_url": final_url,
                "link_pattern": custom_link_pattern,
                "sample_items": [_candidate_to_dict(i) for i in rss_try],
                "detection_note": "XML RSS/Atom beslemesi algılandı.",
            }
        try:
            sm_items = parse_sitemap_bytes(body, source_name=suggested_name, link_pattern=custom_link_pattern, limit=limit)
            if sm_items:
                return {
                    "ok": True,
                    "url": final_url,
                    "suggested_name": suggested_name,
                    "watcher_type": "custom_sitemap",
                    "feed_url": final_url,
                    "link_pattern": custom_link_pattern,
                    "sample_items": [_candidate_to_dict(i) for i in sm_items],
                    "detection_note": "XML Site Haritası (sitemap.xml) algılandı.",
                }
        except Exception:
            pass

    # 3) HTML page: look for page <title> and <link rel="alternate" type="application/rss+xml|atom+xml">
    soup = BeautifulSoup(body.decode("utf-8", errors="replace"), "lxml")
    if soup.title and soup.title.string:
        raw_title = soup.title.string.strip().split("|")[0].split("-")[0].strip()
        if 2 <= len(raw_title) <= 60:
            suggested_name = raw_title

    for link_tag in soup.find_all("link", rel=True, href=True):
        rels = [str(r).lower() for r in (link_tag.get("rel") or [])]
        ltype = str(link_tag.get("type") or "").lower()
        if "alternate" in rels and ("rss" in ltype or "atom" in ltype or "xml" in ltype):
            alt_url = urljoin(final_url, str(link_tag["href"]))
            try:
                validate_public_url(alt_url)
                _, feed_body, _, feed_final = conditional_get(alt_url, timeout_seconds=12.0)
                rss_items = parse_rss_bytes(feed_body, source_name=suggested_name, limit=limit)
                if rss_items:
                    return {
                        "ok": True,
                        "url": final_url,
                        "suggested_name": suggested_name,
                        "watcher_type": "custom_rss",
                        "feed_url": feed_final,
                        "link_pattern": custom_link_pattern,
                        "sample_items": [_candidate_to_dict(i) for i in rss_items],
                        "detection_note": f"HTML sayfasından otomatik RSS akışı bulundu: {feed_final}",
                    }
            except Exception:
                pass

    # 4) Fallback to HTML Link/PDF Watcher directly on this URL
    html_items = parse_html_links(
        body,
        base_url=final_url,
        source_name=suggested_name,
        link_pattern=custom_link_pattern,
        limit=limit,
    )
    ok = len(html_items) > 0
    note = (
        f"HTML Bağlantı/PDF İzleyici yapılandırıldı ({len(html_items)} önizleme bağlantısı bulundu)."
        if ok
        else "Uyarı: Sayfada eşleşen yayın veya PDF bağlantısı bulunamadı (0 önizleme). URL veya link filtresini kontrol edin."
    )
    return {
        "ok": ok,
        "url": final_url,
        "suggested_name": suggested_name,
        "watcher_type": "custom_html",
        "feed_url": "",
        "link_pattern": custom_link_pattern,
        "sample_items": [_candidate_to_dict(i) for i in html_items],
        "detection_note": note,
    }
