"""Pydantic models for isolated per-company profiles."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def slugify_company_name(name: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_name = name.translate(tr_map).lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    return slug or "varsayilan-sirket"


class VoiceProfileSummary(BaseModel):
    document_count: int = 0
    last_trained_at: str | None = None
    tone: str = "Henüz doküman yüklenmedi (Varsayılan Kurumsal Türkçe)"
    avg_sentence_length: float = 0.0
    preferred_phrases: list[str] = Field(default_factory=list)


class CompanyProfile(BaseModel):
    company_id: str = Field(..., min_length=2, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=120)
    sector: str = Field(default="Finans & Kurumsal Strateji")
    brand_color: str = Field(default="#1B365D")
    secondary_color: str = Field(default="#2B6CB0")
    language: Literal["tr", "en"] = "tr"
    notification_mode: Literal["notify_first", "auto_generate_and_notify"] = "notify_first"
    scan_interval_minutes: int = Field(default=60, ge=5, le=10080)
    quiet_hours_start: str | None = Field(default="22:00")
    quiet_hours_end: str | None = Field(default="07:00")
    enabled_pillars: list[str] = Field(
        default_factory=lambda: [
            "macro_central_banking",
            "banking_regulation",
            "capital_markets_fx",
            "trade_tariffs",
            "commodities_esg",
            "fintech_cbdc",
            "corporate_finance_tax",
        ]
    )
    custom_instructions: str = Field(
        default="Türkçe finansal raporlamada net, ölçülü, veriye dayalı ve üst yönetime hazır kurumsal dil kullan."
    )
    archived: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @field_validator("company_id")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        clean = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9\-_]{1,63}", clean):
            raise ValueError("company_id may only contain lowercase letters, numbers, '-' or '_' (min 2 chars).")
        return clean

    @field_validator("brand_color", "secondary_color")
    @classmethod
    def validate_hex_color(cls, value: str) -> str:
        val = value.strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", val):
            raise ValueError("Color must be a 6-digit hex code like #1B365D.")
        return val.upper()
