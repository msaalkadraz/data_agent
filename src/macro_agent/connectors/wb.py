"""Built-in World Bank Documents & Reports API v3 connector."""

from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

from .base import DiscoveredCandidate, FetchOutcome, conditional_get, make_external_id, normalize_pub_date

WB_DEFAULT_API = "https://search.worldbank.org/api/v3/wds?format=json&rows=20&os=0&docty_exact=Policy+Research+Working+Paper"
WB_FALLBACK_API = "https://search.worldbank.org/api/v3/wds?format=json&rows=20&os=0"


def _clean_wb_abstract(doc: dict[str, Any]) -> str:
    raw_abs = doc.get("abstracts")
    if isinstance(raw_abs, dict):
        text = str(raw_abs.get("cdata!") or raw_abs.get("text") or "")
    elif raw_abs is not None:
        text = str(raw_abs)
    else:
        text = ""
    if not text.strip():
        text = str(doc.get("docty") or "")
    if "<" in text and ">" in text:
        text = BeautifulSoup(text, "lxml").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def _parse_wb_payload(body: bytes, source_name: str, limit: int) -> list[DiscoveredCandidate]:
    payload = json.loads(body.decode("utf-8", errors="replace"))
    docs_map = payload.get("documents") or {}
    items: list[DiscoveredCandidate] = []
    for doc_id, doc in docs_map.items():
        if doc_id == "facets" or not isinstance(doc, dict):
            continue
        title = str(doc.get("display_title") or doc.get("title") or "").strip()
        link = str(doc.get("url") or doc.get("guid") or "").strip()
        if not link and doc_id:
            link = f"https://documents.worldbank.org/en/publication/documents-reports/documentdetail/{doc_id}"
        if not title or not link:
            continue
        pdf_url = str(doc.get("pdfurl") or "").strip()
        pub_date = normalize_pub_date(str(doc.get("docdt") or doc.get("repnb") or ""))
        abstract = _clean_wb_abstract(doc)
        items.append(
            DiscoveredCandidate(
                external_id=str(doc_id or make_external_id(link)),
                url=link,
                title=title[:180],
                summary=abstract[:600],
                published_at=pub_date[:32],
                pdf_url=pdf_url,
                source_name=source_name,
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_world_bank_site(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    url = site.get("feed_url") or site["url"]
    try:
        status_code, body, headers, _ = conditional_get(
            url,
            etag=site.get("etag") or "",
            last_modified=site.get("last_modified") or "",
        )
        if status_code == 304:
            return FetchOutcome(
                status="not_modified",
                etag=site.get("etag"),
                last_modified=site.get("last_modified"),
            )
        items = _parse_wb_payload(body, source_name=site["name"], limit=limit)
        if not items and "docty_exact=" in url:
            _, fb_body, fb_headers, _ = conditional_get(WB_FALLBACK_API)
            items = _parse_wb_payload(fb_body, source_name=site["name"], limit=limit)
            headers = fb_headers

        return FetchOutcome(
            status="ok",
            items=items,
            etag=headers.get("etag", site.get("etag")),
            last_modified=headers.get("last-modified", site.get("last_modified")),
        )
    except Exception as exc:
        return FetchOutcome(status="error", error=str(exc))
