"""Pydantic brief output schema and numerical grounding verification."""

from __future__ import annotations

import math
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator


class KeyMetric(BaseModel):
    label: str = Field(..., min_length=1)
    value: str = Field(..., min_length=1)
    context: str = Field(default="")

    @field_validator("context", mode="before")
    @classmethod
    def _coerce_null_str(cls, v: Any) -> str:
        return "" if v is None else str(v)


class BriefSection(BaseModel):
    heading: str = Field(default="")
    body: str = Field(..., min_length=1)

    @field_validator("heading", mode="before")
    @classmethod
    def _coerce_null_heading(cls, v: Any) -> str:
        return "" if v is None else str(v)


class FinancialBrief(BaseModel):
    format_variant: str = Field(default="")
    masthead: str = Field(default="")
    report_title: str = Field(..., min_length=3)
    subject_line: str = Field(default="")
    pillars: list[str] = Field(default_factory=list)
    executive_summary: str = Field(default="")
    key_metrics: list[KeyMetric] = Field(default_factory=list)
    sections: list[BriefSection] = Field(default_factory=list)
    charts: list[dict[str, Any]] = Field(default_factory=list)
    market_impact_tr: str = Field(default="")
    strategic_takeaways_tr: str = Field(default="")

    @field_validator(
        "format_variant",
        "masthead",
        "subject_line",
        "executive_summary",
        "market_impact_tr",
        "strategic_takeaways_tr",
        mode="before",
    )
    @classmethod
    def _coerce_null_strings(cls, v: Any) -> str:
        return "" if v is None else str(v)

    @field_validator("pillars", "key_metrics", "sections", "charts", mode="before")
    @classmethod
    def _coerce_null_lists(cls, v: Any) -> list[Any]:
        return [] if v is None else v


_PCT_RE = re.compile(r"(?:[-+]?\d+(?:[.,]\d+)?\s*%|%\s*[-+]?\d+(?:[.,]\d+)?)")
_WORD_PCT_RE = re.compile(r"\byüzde\s+[-+]?\d+(?:[.,]\d+)?", re.IGNORECASE)
_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])[-+]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)(?![A-Za-z0-9_])"
)
_DATE_SPAN_RE = re.compile(r"\b(?:\d{1,2}\.\d{1,2}\.\d{2,4}|\d{4}[/-]\d{1,2}(?:[/-]\d{1,2})?)\b")
_SCALED_PROSE_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([-+]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?))"
    r"\s*(?:trilyon|milyar|milyon|baz\s*puan[a-zçğıöşü]*|bps|trillion|billion|million)\b",
    re.IGNORECASE,
)
_COMMA_THOUSANDS_RE = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![A-Za-z0-9_])")
_SKIP_BARE_NUMS = {"2024", "2025", "2026", "2027", "2028", "1", "2", "3", "4"}


def _normalize_number_token(token: str) -> str:
    cleaned = re.sub(r"\byüzde\b", "", token, flags=re.IGNORECASE)
    cleaned = cleaned.replace("%", "").replace(" ", "").lstrip("+").strip()
    if not cleaned:
        return ""

    if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+", cleaned):
        cleaned = cleaned.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(?:,\d{3})+\.\d+", cleaned):
        cleaned = cleaned.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+,\d+", cleaned):
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3}){2,}", cleaned):
        cleaned = cleaned.replace(".", "")
    else:
        cleaned = cleaned.replace(",", ".")

    try:
        num = float(cleaned)
        if num.is_integer():
            return str(int(num))
        return f"{num:g}"
    except ValueError:
        return cleaned


def _extract_source_number_tokens(source_text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _NUM_RE.findall(source_text):
        norm = _normalize_number_token(raw)
        if norm:
            tokens.add(norm)
            tokens.add(norm.lstrip("-"))
    for raw_pct in _PCT_RE.findall(source_text):
        norm = _normalize_number_token(raw_pct)
        if norm:
            tokens.add(norm)
            tokens.add(norm.lstrip("-"))
    for raw_wpct in _WORD_PCT_RE.findall(source_text):
        norm = _normalize_number_token(raw_wpct)
        if norm:
            tokens.add(norm)
            tokens.add(norm.lstrip("-"))
    return tokens


def verify_numerical_grounding(
    brief: dict[str, Any],
    source_text: str,
    *,
    language: str = "tr",
) -> dict[str, Any]:
    """Check whether key metric values, percentages, and prose figures match tokens in source text."""
    src_tokens = _extract_source_number_tokens(source_text)
    checked: list[str] = []
    unverified: list[str] = []

    def _is_grounded(raw_token: str, *, is_percentage: bool = False) -> bool:
        norm = _normalize_number_token(raw_token)
        if not norm:
            return True
        if not is_percentage and norm in _SKIP_BARE_NUMS:
            return True
        checked.append(raw_token)
        if norm in src_tokens:
            return True
        # Handle Turkish dot-thousands (e.g. "1.500") matched against English comma-thousands ("1,500")
        stripped = raw_token.strip().lstrip("+")
        if not is_percentage and re.fullmatch(r"-?\d{1,3}\.\d{3}", stripped):
            th_norm = stripped.replace(".", "").lstrip("-")
            if th_norm in src_tokens:
                return True
        return False

    key_metrics = brief.get("key_metrics") or []
    for metric in key_metrics:
        val = str(metric.get("value", ""))
        is_pct = "%" in val or bool(_WORD_PCT_RE.search(val))
        nums = _NUM_RE.findall(val)
        if not nums:
            continue
        for raw_num in nums:
            if not _is_grounded(raw_num, is_percentage=is_pct):
                unverified.append(f"{metric.get('label')}: {val}")

    text_blocks: list[str] = [
        str(brief.get("report_title", "")),
        str(brief.get("subject_line", "")),
        str(brief.get("executive_summary", "")),
        str(brief.get("market_impact_tr", "")),
        str(brief.get("strategic_takeaways_tr", "")),
    ]
    for sec in brief.get("sections", []) or []:
        if isinstance(sec, dict):
            text_blocks.append(str(sec.get("heading", "")))
            text_blocks.append(str(sec.get("body", "")))

    for block in text_blocks:
        if not block:
            continue
        for pct in _PCT_RE.findall(block):
            if not _is_grounded(pct, is_percentage=True):
                unverified.append(pct.strip())
        for wpct in _WORD_PCT_RE.findall(block):
            if not _is_grounded(wpct, is_percentage=True):
                unverified.append(wpct.strip())

        # In prose_essay mode (empty key_metrics), also verify scaled macro numbers & comma-thousands tokens
        if not key_metrics:
            date_free = _DATE_SPAN_RE.sub(" ", block)
            seen_spans: set[str] = set()
            for m in _SCALED_PROSE_NUM_RE.finditer(date_free):
                raw_num = m.group(1)
                norm = _normalize_number_token(raw_num)
                if norm not in seen_spans:
                    seen_spans.add(norm)
                    if not _is_grounded(raw_num, is_percentage=False):
                        unverified.append(m.group(0).strip())
            for raw_th in _COMMA_THOUSANDS_RE.findall(date_free):
                norm = _normalize_number_token(raw_th)
                if norm not in seen_spans:
                    seen_spans.add(norm)
                    if not _is_grounded(raw_th, is_percentage=False):
                        unverified.append(raw_th.strip())

    valid_charts: list[dict[str, Any]] = []
    valid_chart_indices: list[int] = []
    for c_idx, chart in enumerate(brief.get("charts") or []):
        if not isinstance(chart, dict):
            continue
        labels = chart.get("labels") or []
        series_list = chart.get("series") or []
        if not isinstance(labels, list) or not isinstance(series_list, list) or len(labels) < 2 or not series_list:
            continue
        chart_title = str(chart.get("title") or f"#{c_idx + 1}").strip()
        chart_ok = True
        numeric_points = 0
        for ser in series_list:
            if not isinstance(ser, dict):
                chart_ok = False
                continue
            vals = ser.get("values") or []
            if not isinstance(vals, list) or not vals:
                chart_ok = False
                continue
            for val in vals:
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                    chart_ok = False
                    unverified.append(f"Chart '{chart_title}': {val}")
                    continue
                numeric_points += 1
                f_val = float(val)
                raw_val = str(int(f_val)) if f_val.is_integer() else f"{f_val:g}"
                if not _is_grounded(raw_val, is_percentage=True):
                    chart_ok = False
                    unverified.append(f"Chart '{chart_title}': {raw_val}")
        if chart_ok and numeric_points >= 2:
            valid_charts.append(chart)
            valid_chart_indices.append(c_idx)

    ok = len(unverified) == 0
    if language == "en":
        note = (
            f"Numerical grounding verified ({len(checked)} metric(s) matched source text)."
            if ok
            else f"Warning: {len(unverified)} numeric expression(s) did not match source text verbatim: {', '.join(unverified[:4])}."
        )
    else:
        note = (
            f"Sayısal doğrulama başarılı ({len(checked)} metrik kaynak metinde teyit edildi)."
            if ok
            else f"Dikkat: {len(unverified)} sayısal ifade birebir kaynak eşleşmesi göstermedi: {', '.join(unverified[:4])}."
        )
    return {
        "grounding_ok": ok,
        "checked_count": len(checked),
        "unverified": unverified,
        "note": note,
        "valid_charts": valid_charts,
        "valid_chart_indices": valid_chart_indices,
    }
