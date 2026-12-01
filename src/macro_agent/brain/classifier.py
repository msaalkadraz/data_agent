"""7-pillar broad financial domain classifier & non-financial noise gate."""

from __future__ import annotations

import re
from typing import Any

PILLAR_LABELS: dict[str, dict[str, str]] = {
    "macro_central_banking": {
        "tr": "Makroekonomi & Merkez Bankacılığı",
        "en": "Macroeconomics & Central Banking",
    },
    "banking_regulation": {
        "tr": "Bankacılık & Düzenleme",
        "en": "Banking & Regulation",
    },
    "capital_markets_fx": {
        "tr": "Sermaye Piyasaları & Döviz",
        "en": "Capital Markets & FX",
    },
    "trade_tariffs": {
        "tr": "Uluslararası Ticaret & Tarifeler",
        "en": "International Trade & Tariffs",
    },
    "commodities_esg": {
        "tr": "Emtia & ESG / Sürdürülebilir Finans",
        "en": "Commodities & ESG Finance",
    },
    "fintech_cbdc": {
        "tr": "Fintek, Ödemeler & CBDC",
        "en": "Fintech, Payments & CBDC",
    },
    "corporate_finance_tax": {
        "tr": "Kurumsal Finans, UFRS & Vergi",
        "en": "Corporate Finance, IFRS & Tax",
    },
}

_PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "macro_central_banking": (
        "inflation", "enflasyon", "monetary policy", "para politikası", "interest rate", "policy rate",
        "faiz", "central bank", "merkez bankası", "tcmb", "fed", "ecb", "gdp", "gsyh", "growth",
        "büyüme", "fiscal", "maliye", "budget", "bütçe", "debt", "borç", "weo", "world economic outlook",
        "output gap", "current account", "cari açık", "cari denge", "recession", "resesyon", "bis", "imf", "oecd",
    ),
    "banking_regulation": (
        "bank", "banka", "basel", "capital adequacy", "sermaye yeterlilik", "cet1", "tier 1", "liquidity",
        "likidite", "npl", "takipteki kredi", "financial stability", "finansal istikrar", "macroprudential",
        "makro ihtiyati", "stress test", "stres testi", "supervision", "bddk", "eba", "fsb", "prudential",
        "credit risk", "kredi riski", "deposit insurance", "mevduat", "solvency", "resolution",
    ),
    "capital_markets_fx": (
        "bond", "tahvil", "yield", "getiri", "spread", "eurobond", "cds", "equity", "hisse", "stock",
        "borsa", "bist", "fx", "exchange rate", "döviz", "currency", "kur", "swap", "derivatives",
        "türev", "capital market", "sermaye piyasası", "spk", "sec", "esma", "iosco", "ipo", "halka arz",
        "credit rating", "kredi notu", "portfolio", "portföy", "fixed income",
    ),
    "trade_tariffs": (
        "trade", "ticaret", "tariff", "tarife", "gümrük", "customs", "export", "ihracat", "import",
        "ithalat", "wto", "unctad", "fdi", "foreign direct investment", "doğrudan yatırım", "supply chain",
        "tedarik zinciri", "anti-dumping", "subsidy", "sübvansiyon", "protectionism", "services trade",
    ),
    "commodities_esg": (
        "commodity", "emtia", "oil", "petrol", "brent", "natural gas", "doğal gaz", "gold", "altın",
        "metal", "energy transition", "enerji", "esg", "climate", "iklim", "green bond", "yeşil tahvil",
        "carbon", "karbon", "cbam", "skdm", "sustainable finance", "sürdürülebilir", "taxonomy",
    ),
    "fintech_cbdc": (
        "cbdc", "digital currency", "dijital para", "fintech", "payment", "ödeme", "rtgs", "fast",
        "cross-border", "sınır ötesi", "stablecoin", "crypto", "kripto", "tokenization", "tokenized",
        "tokenizasyon", "open banking", "açık bankacılık", "instant payment", "ai in finance",
        "cyber resilience",
    ),
    "corporate_finance_tax": (
        "corporate", "kurumsal", "tax", "vergi", "pillar two", "minimum tax", "ifrs", "ufrs", "tfrs",
        "accounting", "muhasebe", "audit", "denetim", "m&a", "birleşme", "ebitda", "favök", "wacc",
        "valuation", "değerleme", "working capital", "işletme sermayesi", "insolvency", "konkordato",
    ),
}

_PILLAR_REGEXES: dict[str, tuple[re.Pattern[str], ...]] = {
    pillar_id: tuple(re.compile(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", re.IGNORECASE) for kw in keywords)
    for pillar_id, keywords in _PILLAR_KEYWORDS.items()
}

_NOISE_PATTERNS = (
    r"\bjob vacanc",
    r"\bcareers?\b",
    r"\binternship\b",
    r"\brecruitment notice\b",
    r"\bjanitorial\b",
    r"\bcatering services?\b",
    r"\bclean(ing)? services?\b",
    r"\bsecurity guard\b",
    r"\bpersonel alım ilanı\b",
    r"\byemek ihalesi\b",
    r"\bpicnic\b",
    r"\bpiknik\b",
    r"\bcafeteria\b",
    r"\bcanteen\b",
    r"\bmaintenance notice\b",
    r"\bholiday closure\b",
    r"\boffice closure\b",
    r"\bparking permit\b",
    r"\blost and found\b",
    r"\bstaff party\b",
)

_WEAK_FINANCE_DOC_RE = re.compile(
    r"(?<!\w)(?:working paper|research paper|policy paper|discussion paper|economic|financial|finance|"
    r"monetary|fiscal|macro|bank|banking|central bank|trade|tariff|market|markets|outlook|stability|"
    r"regulation|supervision|tax|investment|statistics|statistical|bulletin|quarterly|survey|"
    r"speech|remarks|gdp|inflation|debt|credit|capital|currency|payment|climate|carbon|esg|"
    r"rapor|bülten|ekonomi|finans|para|politika|piyasa|istatistik|tebliğ|yönetmelik|analiz|çalışma)(?!\w)",
    re.IGNORECASE,
)


def classify_financial_item(
    title: str,
    summary: str = "",
    *,
    enabled_pillars: list[str] | None = None,
    source_is_trusted_finance: bool = True,
) -> dict[str, Any]:
    """Classify any publication across the 7 financial pillars and filter non-financial noise."""
    text = f"{title} {summary}".lower()

    for pat in _NOISE_PATTERNS:
        if re.search(pat, text):
            return {
                "is_financial": False,
                "pillars": [],
                "pillar_labels_tr": [],
                "relevance_score": 0.0,
                "reason": "Non-financial HR/administrative noise filtered out.",
            }

    matched: list[tuple[str, int]] = []
    allowed = set(enabled_pillars) if enabled_pillars else set(_PILLAR_KEYWORDS.keys())

    for pillar_id, patterns in _PILLAR_REGEXES.items():
        if pillar_id not in allowed:
            continue
        hits = sum(1 for rx in patterns if rx.search(text))
        if hits > 0:
            matched.append((pillar_id, hits))

    matched.sort(key=lambda x: x[1], reverse=True)
    pillars = [p for p, _ in matched]
    total_hits = sum(h for _, h in matched)

    if pillars:
        score = min(1.0, 0.35 + 0.15 * total_hits)
        is_financial = True
        reason = "Matched financial pillars"
    elif source_is_trusted_finance and len(title.strip()) >= 8 and _WEAK_FINANCE_DOC_RE.search(text):
        # Core financial institutions & user-added financial sites often publish concise report titles
        # e.g., "Working Paper No. 1210" or "Annual Economic Report"
        score = 0.40
        pillars = ["macro_central_banking"] if "macro_central_banking" in allowed else (list(allowed)[:1] or ["macro_central_banking"])
        is_financial = True
        reason = "Trusted financial institution fallback"
    else:
        score = 0.10
        is_financial = False
        reason = "No financial signals"

    return {
        "is_financial": is_financial,
        "pillars": pillars,
        "pillar_labels_tr": [PILLAR_LABELS[p]["tr"] for p in pillars if p in PILLAR_LABELS],
        "relevance_score": round(score, 3),
        "reason": reason,
    }
