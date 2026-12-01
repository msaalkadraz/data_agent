"""Unified connector registry for BIS, WB, WTO, IMF, OECD, UNCTAD, and Custom RSS/Sitemap/HTML sites."""

from __future__ import annotations

from typing import Any

from .base import FetchOutcome
from .bis import fetch_bis_site
from .custom import fetch_custom_or_feed_site
from .imf import fetch_imf_site
from .oecd import fetch_oecd_site
from .unctad import fetch_unctad_site
from .wb import fetch_world_bank_site
from .wto import fetch_wto_site

_BUILTIN_DISPATCH = {
    "builtin_bis": fetch_bis_site,
    "builtin_wb": fetch_world_bank_site,
    "builtin_wto": fetch_wto_site,
    "builtin_imf": fetch_imf_site,
    "builtin_oecd": fetch_oecd_site,
    "builtin_unctad": fetch_unctad_site,
}


def fetch_site_items(site: dict[str, Any], limit: int = 20) -> FetchOutcome:
    """Dispatch uniformly across the 6 built-in financial institutions and unlimited custom websites."""
    watcher_type = str(site.get("watcher_type") or "").lower()
    handler = _BUILTIN_DISPATCH.get(watcher_type)
    if handler is not None:
        return handler(site, limit=limit)
    return fetch_custom_or_feed_site(site, limit=limit)
