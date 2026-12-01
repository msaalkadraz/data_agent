"""Company-specific Turkish/English corporate voice, structural, and layout DNA analyzer."""

from __future__ import annotations

import io
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pdfplumber
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from PIL import Image, ImageChops
from pypdf import PdfReader

from macro_agent.extractors.parser import extract_text_from_local_file
from macro_agent.profiles.manager import ProfileManager
from macro_agent.profiles.schema import CompanyProfile
from macro_agent.security.sandbox import WorkspaceGuard

_TR_STOPWORDS = {
    "ve", "ile", "bir", "bu", "şu", "o", "için", "olarak", "olan", "da", "de", "ki", "mi", "mu", "mı", "mü",
    "daha", "en", "çok", "az", "gibi", "kadar", "sonra", "önce", "ise", "veya", "ya", "hem", "ancak", "fakat",
    "lakin", "üzerine", "tarafından", "arasında", "göre", "karşı", "yönelik", "ilişkin", "kapsamında",
    "dolayı", "rağmen", "buna", "şekilde", "durumda", "halinde", "her", "tüm", "bazı", "diğer", "aynı",
    "the", "and", "of", "in", "to", "for", "on", "with", "at", "by", "from", "is", "are", "was", "were",
}

_VERB_ENDINGS_RE = re.compile(
    r"\b[a-zçğıöşü]+(?:"
    r"mektedir|maktadır|mektedirler|maktadırlar|"
    r"miştir|mıştır|muştur|müştür|miştirler|mıştırlar|"
    r"malıdır|melidir|malıdırlar|melidirler|"
    r"abilir|ebilir|abilmektedir|ebilmektedir|"
    r"lmüştür|lmuştur|lmektedir|lmaktadır|"
    r"acaktır|ecektir|acağı|eceği"
    r")\b",
    re.IGNORECASE,
)
_PASSIVE_ENDINGS_RE = _VERB_ENDINGS_RE

_PAGE_NUM_RE = re.compile(r"^(?:\d+\s*/\s*\d+|(?:Sayfa|Page)\s+\d+(?:\s*/\s*\d+)?)$", re.IGNORECASE)
_DATE_ONLY_RE = re.compile(r"^(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})$")
_CHART_SECTION_RE = re.compile(r"^\d+\.\d+\s+")
_CHART_CAPTION_RE = re.compile(
    r"(?:\((?:[^)]*[-–]\s*)?(?:%|yüzde|baz puan|trilyon\s+\w+|ons|sol eksen|sağ eksen)[^)]*\)\s*$|"
    r"\((?:%|yüzde|baz puan)\))",
    re.IGNORECASE,
)
_PURE_NUM_SERIES_RE = re.compile(r"^[-+]?\d+(?:[.,]\d+)?(?:\s+[-+]?\d+(?:[.,]\d+)?)*$")
_KONU_PREFIX_RE = re.compile(r"^(?:Konu|Subject)\s*:", re.IGNORECASE)


def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[a-zçğıöşüA-ZÇĞİÖŞÜ]{2,}", text.lower())


def _clean_font_name(raw_name: str) -> str:
    # Strip PDF subset tag like 'BCDJEE+Calibri-Bold' -> 'Calibri'
    name = raw_name.split("+", 1)[-1].split(",")[0].split("-")[0].strip()
    if not name or name.startswith("___") or "WRD_EMBED" in name.upper():
        return ""
    mapping = {
        "TimesNewRomanPSMT": "Times New Roman",
        "TimesNewRomanPS": "Times New Roman",
        "ArialMT": "Arial",
    }
    return mapping.get(name, name)


def _pdf_color_to_rgb(color: Any) -> tuple[int, int, int] | None:
    try:
        if isinstance(color, (list, tuple)):
            if len(color) == 1:
                g = max(0, min(255, round(float(color[0]) * 255)))
                return (g, g, g)
            if len(color) == 3:
                r, g, b = (max(0, min(255, round(float(c) * 255))) for c in color)
                return (r, g, b)
            if len(color) >= 4:
                c, m, y, k = (max(0.0, min(1.0, float(v))) for v in color[:4])
                r = max(0, min(255, round(255 * (1.0 - c) * (1.0 - k))))
                g = max(0, min(255, round(255 * (1.0 - m) * (1.0 - k))))
                b = max(0, min(255, round(255 * (1.0 - y) * (1.0 - k))))
                return (r, g, b)
        elif isinstance(color, (int, float)):
            g = max(0, min(255, round(float(color) * 255)))
            return (g, g, g)
    except Exception:
        return None
    return None


def _pdf_color_to_hex(color: Any) -> str:
    rgb = _pdf_color_to_rgb(color)
    if rgb is None:
        return "#000000"
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _hex_to_rgb_tuple(hex_color: str) -> tuple[int, int, int]:
    clean = hex_color.lstrip("#")
    if len(clean) != 6:
        return (0, 0, 0)
    try:
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except ValueError:
        return (0, 0, 0)


def _is_non_grayscale_rgb(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    if r > 238 and g > 238 and b > 238:
        return False
    if r < 20 and g < 20 and b < 20:
        return False
    return (max(r, g, b) - min(r, g, b)) >= 20


def _rgb_distance(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    return math.sqrt((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)


def _trim_logo_image(pil_img: Image.Image, *, pad: int = 8) -> bytes | None:
    """Trim transparent or near-white background around a logo image with padding."""
    try:
        rgba = pil_img.convert("RGBA")
        r_ch, g_ch, b_ch, a_ch = rgba.split()
        r_mask = r_ch.point(lambda p: 255 if p < 245 else 0)
        g_mask = g_ch.point(lambda p: 255 if p < 245 else 0)
        b_mask = b_ch.point(lambda p: 255 if p < 245 else 0)
        a_mask = a_ch.point(lambda p: 255 if p > 15 else 0)
        non_white = ImageChops.lighter(ImageChops.lighter(r_mask, g_mask), b_mask)
        fg_mask = ImageChops.darker(non_white, a_mask)
        bbox = fg_mask.getbbox()
        if not bbox:
            return None
        x0, y0, x1, y1 = bbox
        if (x1 - x0) < 12 or (y1 - y0) < 10:
            return None
        x0 = max(0, x0 - pad)
        y0 = max(0, y0 - pad)
        x1 = min(rgba.width, x1 + pad)
        y1 = min(rgba.height, y1 + pad)
        cropped = rgba.crop((x0, y0, x1, y1))
        if cropped.width > 1200:
            new_h = max(1, round(cropped.height * (1200 / cropped.width)))
            cropped = cropped.resize((1200, new_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _extract_primary_logo_bytes(doc_paths: list[Path]) -> bytes | None:
    """Extract and trim primary header logo PNG bytes from uploaded PDF or DOCX training documents."""
    for path in doc_paths:
        if path.suffix.lower() != ".pdf" or not path.exists():
            continue
        try:
            with pdfplumber.open(str(path)) as pdf:
                if not pdf.pages:
                    continue
                p0 = pdf.pages[0]
                pw = float(p0.width or 595.32)
                ph = float(p0.height or 841.92)
                plumber_imgs = list(p0.images or [])

            reader = PdfReader(str(path))
            if not reader.pages:
                continue
            r_imgs = list(reader.pages[0].images or [])
            for img_obj in r_imgs:
                try:
                    pil_img = getattr(img_obj, "image", None)
                    if pil_img is None:
                        pil_img = Image.open(io.BytesIO(img_obj.data))
                except Exception:
                    continue

                stem = Path(str(getattr(img_obj, "name", "") or "")).stem.lstrip("/")
                matched: dict[str, Any] | None = None
                for p_im in plumber_imgs:
                    p_name = str(p_im.get("name") or "").lstrip("/")
                    if stem and p_name and stem == p_name:
                        matched = p_im
                        break
                if matched is None:
                    for p_im in plumber_imgs:
                        srcsize = tuple(p_im.get("srcsize") or ())
                        if srcsize == pil_img.size:
                            matched = p_im
                            break

                if matched is not None:
                    mw = float(matched.get("width") or 0.0)
                    mh = float(matched.get("height") or 0.0)
                    mtop = float(matched.get("top") or 0.0)
                    if mw >= 0.75 * pw and mh >= 0.75 * ph:
                        band_h = max(1, int(pil_img.height * 0.18))
                        band = pil_img.crop((0, 0, pil_img.width, band_h))
                        trimmed = _trim_logo_image(band, pad=8)
                        if trimmed:
                            return trimmed
                    elif mtop < 0.25 * ph and mh < 0.35 * ph and mw >= 20.0 and mh >= 12.0:
                        trimmed = _trim_logo_image(pil_img, pad=8)
                        if trimmed:
                            return trimmed
                else:
                    ratio = pil_img.height / max(1, pil_img.width)
                    if pil_img.width >= 400 and pil_img.height >= 550 and 1.15 <= ratio <= 1.65:
                        band_h = max(1, int(pil_img.height * 0.18))
                        band = pil_img.crop((0, 0, pil_img.width, band_h))
                        trimmed = _trim_logo_image(band, pad=8)
                        if trimmed:
                            return trimmed
                    elif 24 <= pil_img.width <= 1200 and 12 <= pil_img.height <= 300:
                        trimmed = _trim_logo_image(pil_img, pad=8)
                        if trimmed:
                            return trimmed
        except Exception:
            continue

    for path in doc_paths:
        if path.suffix.lower() != ".docx" or not path.exists():
            continue
        try:
            docx_obj = Document(str(path))
            candidate_parts: list[Any] = []
            for sec in docx_obj.sections:
                candidate_parts.append(sec.header)
                if sec.different_first_page_header_footer:
                    candidate_parts.append(sec.first_page_header)
            for hdr in candidate_parts:
                for rel in hdr.part.rels.values():
                    if "image" in str(getattr(rel, "reltype", "")).lower():
                        try:
                            pil_img = Image.open(io.BytesIO(rel.target_part.blob))
                            trimmed = _trim_logo_image(pil_img, pad=8)
                            if trimmed:
                                return trimmed
                        except Exception:
                            continue
            for rel in docx_obj.part.rels.values():
                if "image" in str(getattr(rel, "reltype", "")).lower():
                    try:
                        pil_img = Image.open(io.BytesIO(rel.target_part.blob))
                        if pil_img.width >= 24 and pil_img.height >= 16 and pil_img.height <= 360:
                            trimmed = _trim_logo_image(pil_img, pad=8)
                            if trimmed:
                                return trimmed
                    except Exception:
                        continue
        except Exception:
            continue
    return None


def _extract_brand_colors_from_pdf_and_image(
    doc_paths: list[Path],
    logo_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Extract primary/secondary brand colors, chart palette, and frame color from docs and logo image."""
    logo_colors: Counter[tuple[int, int, int]] = Counter()
    chart_colors: Counter[tuple[int, int, int]] = Counter()
    frame_colors: Counter[tuple[int, int, int]] = Counter()
    text_accent_colors: Counter[tuple[int, int, int]] = Counter()

    if logo_bytes:
        try:
            img = Image.open(io.BytesIO(logo_bytes)).convert("RGBA")
            img.thumbnail((160, 160), Image.Resampling.LANCZOS)
            pixels = img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()
            for r, g, b, a in pixels:
                if a <= 30:
                    continue
                rgb = (r, g, b)
                if _is_non_grayscale_rgb(rgb):
                    bucket = (min(255, (r // 8) * 8 + 4), min(255, (g // 8) * 8 + 4), min(255, (b // 8) * 8 + 4))
                    logo_colors[bucket] += 1
        except Exception:
            pass

    for path in doc_paths:
        ext = path.suffix.lower()
        if ext == ".pdf" and path.exists():
            try:
                with pdfplumber.open(str(path)) as pdf:
                    for page in pdf.pages[:4]:
                        for obj in (page.curves or []) + (page.lines or []):
                            for key, weight in (("stroking_color", 2), ("non_stroking_color", 1)):
                                rgb = _pdf_color_to_rgb(obj.get(key))
                                if rgb and _is_non_grayscale_rgb(rgb):
                                    chart_colors[rgb] += weight
                        for rect in (page.rects or []):
                            s_rgb = _pdf_color_to_rgb(rect.get("stroking_color"))
                            f_rgb = _pdf_color_to_rgb(rect.get("non_stroking_color"))
                            if s_rgb and _is_non_grayscale_rgb(s_rgb):
                                chart_colors[s_rgb] += 2
                                frame_colors[s_rgb] += 2
                            elif s_rgb and not (s_rgb[0] > 235 and s_rgb[1] > 235 and s_rgb[2] > 235):
                                if max(s_rgb) - min(s_rgb) >= 8 or 40 <= s_rgb[0] <= 210:
                                    frame_colors[s_rgb] += 1
                            if f_rgb and _is_non_grayscale_rgb(f_rgb):
                                chart_colors[f_rgb] += 1
                        for ch in (page.chars or [])[:600]:
                            rgb = _pdf_color_to_rgb(ch.get("non_stroking_color"))
                            if rgb and _is_non_grayscale_rgb(rgb):
                                text_accent_colors[rgb] += 1
            except Exception:
                continue
        elif ext == ".docx" and path.exists():
            try:
                docx_obj = Document(str(path))
                for p in docx_obj.paragraphs[:60]:
                    for run in p.runs:
                        if run.font and run.font.color and run.font.color.rgb:
                            rgb = _hex_to_rgb_tuple(str(run.font.color.rgb))
                            if _is_non_grayscale_rgb(rgb):
                                text_accent_colors[rgb] += max(1, len(run.text.strip()))
            except Exception:
                continue

    # Select primary color (prefer logo > text accent > chart color)
    primary_rgb: tuple[int, int, int] | None = None
    for bucket_counter in (logo_colors, text_accent_colors, chart_colors):
        if bucket_counter:
            primary_rgb = bucket_counter.most_common(1)[0][0]
            break

    primary_hex = _rgb_to_hex(primary_rgb) if primary_rgb else "#1B365D"

    # Select secondary color distinct from primary
    combined_accent = Counter()
    combined_accent.update(chart_colors)
    combined_accent.update(logo_colors)
    combined_accent.update(text_accent_colors)

    secondary_rgb: tuple[int, int, int] | None = None
    ref_primary = primary_rgb or _hex_to_rgb_tuple(primary_hex)
    for rgb, _ in combined_accent.most_common(30):
        if _rgb_distance(rgb, ref_primary) >= 45.0:
            secondary_rgb = rgb
            break
    secondary_hex = _rgb_to_hex(secondary_rgb) if secondary_rgb else "#2B6CB0"

    # Build chart palette: chart colors first, then logo/text accents, deduplicated
    palette_rgbs: list[tuple[int, int, int]] = []
    ordered_candidates = (
        [c for c, _ in chart_colors.most_common(25)]
        + [c for c, _ in logo_colors.most_common(10)]
        + [c for c, _ in text_accent_colors.most_common(10)]
    )
    for rgb in ordered_candidates:
        if all(_rgb_distance(rgb, ex) >= 32.0 for ex in palette_rgbs):
            palette_rgbs.append(rgb)
        if len(palette_rgbs) >= 6:
            break

    default_palette = ["#156082", "#C8102E", "#2F5597", "#3B7D23", "#D97706"]
    chart_palette = [_rgb_to_hex(c) for c in palette_rgbs]
    for fb_hex in default_palette:
        if len(chart_palette) >= 5:
            break
        fb_rgb = _hex_to_rgb_tuple(fb_hex)
        if all(_rgb_distance(fb_rgb, _hex_to_rgb_tuple(ex)) >= 32.0 for ex in chart_palette):
            chart_palette.append(fb_hex)

    if frame_colors:
        table_frame = _rgb_to_hex(frame_colors.most_common(1)[0][0])
    elif secondary_rgb is not None:
        table_frame = secondary_hex
    elif chart_palette:
        table_frame = chart_palette[0]
    else:
        table_frame = "#CBD5E1"

    return {
        "primary": primary_hex,
        "secondary": secondary_hex,
        "chart_palette": chart_palette,
        "text": "#000000",
        "muted": "#595959",
        "table_frame": table_frame,
    }


def _is_chart_or_noise_line(
    line: str,
    *,
    repeated_headers: set[str] | None = None,
    exclude_titles: set[str] | None = None,
) -> bool:
    s = line.strip()
    if not s:
        return True
    if "|" in s or s.startswith("[Tablo "):
        return True
    if _PAGE_NUM_RE.fullmatch(s) or _DATE_ONLY_RE.fullmatch(s) or _PURE_NUM_SERIES_RE.fullmatch(s):
        return True
    if repeated_headers and s in repeated_headers:
        return True
    if exclude_titles and s in exclude_titles:
        return True
    if _CHART_SECTION_RE.match(s):
        return True
    if len(s) <= 115 and not s.endswith((".", "!", "?")) and _CHART_CAPTION_RE.search(s):
        return True

    # All-caps ticker / country / short uppercase lists (e.g. "GOOGLE META NVDIA APPLE AMAZON")
    words = s.split()
    alpha_words = [w for w in words if any(ch.isalpha() for ch in w)]
    if len(alpha_words) >= 2 and len(s) <= 90 and not s.endswith((".", "!", "?")):
        if all(w.isupper() for w in alpha_words):
            return True

    # Numeric-heavy chart / axis lines (>35% digits or chart symbols among non-whitespace characters)
    no_ws = re.sub(r"\s+", "", s)
    if no_ws:
        num_sym = sum(1 for ch in no_ws if ch.isdigit() or not (ch.isalpha() or ch in ",.;:?!'\"“”’()-"))
        # Also count dot/slash inside date-like axis strings (e.g. 4.8.98 4.8.02)
        date_like_tokens = len(re.findall(r"\b\d{1,4}[./]\d{1,2}(?:[./]\d{2,4})?\b", s))
        if num_sym / len(no_ws) > 0.35:
            return True
        if date_like_tokens >= 3 and len(s) <= 95:
            return True

    # Short non-sentence axis legends with >= 3 bare numeric tokens or >= 2 maturity tokens (e.g. "5 Yıl 10 yıl")
    if len(s) <= 75 and not s.endswith((".", "!", "?")):
        bare_nums = re.findall(r"\b\d+(?:[.,]\d+)?\b", s)
        if len(bare_nums) >= 3:
            return True
        if len(re.findall(r"\b\d+\s*(?:yıl|ay|gün|hafta|year|yr|mo)\b", s, re.IGNORECASE)) >= 2:
            return True

    return False


def filter_prose_lines(
    text: str,
    *,
    exclude_titles: set[str] | None = None,
    keep_headings: bool = True,
) -> list[str]:
    """Filter PDF/table/chart noise from extracted text while preserving genuine prose lines."""
    raw_lines = text.splitlines()
    short_counts: Counter[str] = Counter()
    in_table_block = False
    for ln in raw_lines:
        s = ln.strip()
        if s.startswith("[Tablo "):
            in_table_block = True
            continue
        if in_table_block:
            if not s:
                in_table_block = False
            continue
        if s and len(s) <= 70 and not s.endswith((".", "!", "?")):
            short_counts[s] += 1
        elif s and _DATE_ONLY_RE.fullmatch(s):
            short_counts[s] += 1

    repeated_headers = {k for k, cnt in short_counts.items() if cnt >= 2}

    kept: list[str] = []
    in_table_block = False
    skip_next_paren_close = False
    for ln in raw_lines:
        s = ln.strip()
        if s.startswith("[Tablo "):
            in_table_block = True
            continue
        if in_table_block:
            if not s:
                in_table_block = False
            continue
        if skip_next_paren_close:
            skip_next_paren_close = False
            if ")" in s and not s.endswith((".", "!", "?")):
                continue
        if not s:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if (
            "(" in s
            and ")" not in s
            and len(s) <= 75
            and len(s.split()) <= 7
            and not s.endswith((".", "!", "?", ","))
        ):
            skip_next_paren_close = True
            continue
        if _is_chart_or_noise_line(s, repeated_headers=repeated_headers, exclude_titles=exclude_titles):
            continue
        if not keep_headings and len(s.split()) <= 6 and not s.endswith((".", "!", "?")):
            continue
        kept.append(s)
    return kept


def filter_prose_text(text: str, *, exclude_titles: set[str] | None = None) -> str:
    """Reconstruct clean prose paragraphs from extracted document text for style analysis & RAG."""
    lines = filter_prose_lines(text, exclude_titles=exclude_titles, keep_headings=True)
    has_punctuated_prose = bool(re.search(r"[.!?](?:\s|$)", "\n".join(lines)))

    # First pass: drop clusters of >=2 consecutive short unpunctuated lines (chart legends/axes)
    # and trailing short unpunctuated lines with no prose following them.
    def _is_short_unpunctuated(ln: str) -> bool:
        return (
            bool(ln)
            and not _KONU_PREFIX_RE.match(ln)
            and len(ln) <= 75
            and len(ln.split()) <= 8
            and not ln.endswith((".", "!", "?", ",", ";", ":"))
        )

    cleaned_lines: list[str] = []
    if has_punctuated_prose:
        i = 0
        n = len(lines)
        while i < n:
            ln = lines[i]
            if not ln:
                if cleaned_lines and cleaned_lines[-1] != "":
                    cleaned_lines.append("")
                i += 1
                continue
            if _is_short_unpunctuated(ln):
                run_items: list[str] = [ln]
                j = i + 1
                while j < n:
                    nxt = lines[j]
                    if not nxt:
                        j += 1
                        continue
                    if _is_short_unpunctuated(nxt):
                        run_items.append(nxt)
                        j += 1
                        continue
                    break
                # Check if actual prose follows this run
                has_prose_after = any(
                    lines[k]
                    and not _is_short_unpunctuated(lines[k])
                    and (len(lines[k]) >= 40 or bool(re.search(r"[.!?]", lines[k])))
                    for k in range(j, n)
                )
                if len(run_items) == 1 and has_prose_after and run_items[0][0].isupper():
                    cleaned_lines.append(run_items[0])
                i = j
                continue
            cleaned_lines.append(ln)
            i += 1
    else:
        cleaned_lines = list(lines)

    paragraphs: list[str] = []
    buf: list[str] = []

    def _flush() -> None:
        if buf:
            joined = " ".join(buf)
            if not (
                len(buf) >= 3
                and all(len(x.split()) <= 6 and not x.endswith((".", "!", "?", ",")) for x in buf)
                and not re.search(r"[.!?]", joined)
            ):
                paragraphs.append(joined)
            buf.clear()

    for ln in cleaned_lines:
        if not ln:
            _flush()
            continue
        is_short_heading = (
            len(ln) <= 75
            and len(ln.split()) <= 8
            and not ln.endswith((".", "!", "?", ",", ";", ":"))
            and ln[0].isupper()
        )
        if _KONU_PREFIX_RE.match(ln) or is_short_heading:
            _flush()
            paragraphs.append(ln)
            continue
        buf.append(ln)
    _flush()
    return "\n\n".join(paragraphs)


def _extract_prose_sentences(clean_text: str) -> list[str]:
    """Extract genuine prose sentences without letting short headings/fragments skew sentence length."""
    sentences: list[str] = []
    blocks = [b.strip() for b in re.split(r"\n{2,}", clean_text) if b.strip()]
    has_punctuated = bool(re.search(r"[.!?](?:\s|$)", clean_text))

    for blk in blocks:
        if _KONU_PREFIX_RE.match(blk):
            continue
        if has_punctuated and not re.search(r"[.!?]", blk):
            # Standalone short heading or chart label fragment without sentence-ending punctuation
            continue
        for s in re.split(r"(?<=[.!?])\s+", blk):
            st = s.strip()
            words = st.split()
            if len(words) < 4:
                continue
            # Require at least 2 words containing lowercase letters (rules out uppercase ticker/label leftovers)
            lower_words = sum(1 for w in words if any(ch.islower() for ch in w))
            if lower_words < 2:
                continue
            if has_punctuated and not st.endswith((".", "!", "?")):
                continue
            sentences.append(st)

    if not sentences and clean_text.strip():
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_text) if len(s.strip().split()) >= 4]
    return sentences


def _group_pdf_words_to_lines(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = []
    cur_y: float | None = None
    cur: list[dict[str, Any]] = []
    for wd in sorted(words, key=lambda x: (round(float(x["top"]), 1), float(x["x0"]))):
        top = float(wd["top"])
        if cur_y is None or abs(top - cur_y) > 3.0:
            if cur:
                lines.append(cur)
            cur = [wd]
            cur_y = top
        else:
            cur.append(wd)
    if cur:
        lines.append(cur)
    return lines


def _inspect_pdf_geometry(resolved: Path) -> dict[str, Any]:
    """Measure exact page geometry, header/footer bands, fonts, colors, and opening style of a PDF."""
    font_counts: Counter[tuple[str, float]] = Counter()
    body_colors: Counter[str] = Counter()
    heading_colors: Counter[str] = Counter()
    left_margins_pt: list[float] = []
    right_margins_pt: list[float] = []
    top_margins_pt: list[float] = []
    bottom_margins_pt: list[float] = []
    header_tops_pt: list[float] = []
    footer_bottoms_pt: list[float] = []
    header_lines_by_page: list[list[str]] = []
    has_page_numbers = False
    justified_lines = 0
    prose_lines_count = 0

    page_w_pt = 595.32
    page_h_pt = 841.92
    doc_masthead = ""
    doc_uses_konu = False
    doc_title_alignment = "left"
    doc_title_text = ""

    try:
        with pdfplumber.open(str(resolved)) as pdf:
            if pdf.pages:
                page_w_pt = float(pdf.pages[0].width)
                page_h_pt = float(pdf.pages[0].height)

            for p_idx, page in enumerate(pdf.pages[:4]):
                pw = float(page.width)
                ph = float(page.height)
                words = page.extract_words(extra_attrs=["fontname", "size", "non_stroking_color"]) or []
                lines = _group_pdf_words_to_lines(words)
                p_headers: list[str] = []
                p_header_tops: list[float] = []
                p_body_tops: list[float] = []
                p_body_bottoms: list[float] = []

                for ln in lines:
                    txt = " ".join(str(w["text"]) for w in ln).strip()
                    if not txt:
                        continue
                    ltop = min(float(w["top"]) for w in ln)
                    lbot = max(float(w["bottom"]) for w in ln)
                    lx0 = min(float(w["x0"]) for w in ln)
                    lx1 = max(float(w["x1"]) for w in ln)
                    sz = round(float(ln[0].get("size") or 11.0), 1)
                    col_hex = _pdf_color_to_hex(ln[0].get("non_stroking_color"))

                    if ltop < 80.0:
                        p_header_tops.append(ltop)
                        p_headers.append(txt)
                        continue
                    if ltop > ph - 80.0:
                        if _PAGE_NUM_RE.fullmatch(txt):
                            has_page_numbers = True
                            footer_bottoms_pt.append(ph - lbot)
                        continue

                    if 80.0 <= ltop <= 165.0 and sz >= 10.0:
                        p_body_tops.append(ltop)

                    # Body region: distinguish prose lines from chart axes/legends
                    if len(ln) >= 5 and sz >= 10.0 and not _is_chart_or_noise_line(txt):
                        prose_lines_count += 1
                        left_margins_pt.append(lx0)
                        p_body_bottoms.append(ph - lbot)
                        if not txt.endswith((".", "!", "?")):
                            # Wrapped full line inside a paragraph
                            rm = pw - lx1
                            right_margins_pt.append(rm)
                            if abs(rm - lx0) <= 16.0 or rm <= 75.0:
                                justified_lines += 1
                        body_colors[col_hex] += len(ln)

                    if p_idx == 0 and 80.0 <= ltop <= 200.0 and not doc_title_text:
                        if _KONU_PREFIX_RE.match(txt):
                            doc_uses_konu = True
                            doc_title_text = txt
                            doc_title_alignment = "left"
                            heading_colors[col_hex] += 1
                        elif len(txt) <= 85 and not txt.endswith((".", ",")) and "Bold" in str(ln[0].get("fontname", "")):
                            doc_title_text = txt
                            center_x = (lx0 + lx1) / 2.0
                            doc_title_alignment = "center" if abs(center_x - pw / 2.0) <= 35.0 else "left"
                            heading_colors[col_hex] += 1

                if p_header_tops:
                    header_tops_pt.append(min(p_header_tops))
                if p_body_tops:
                    top_margins_pt.append(min(p_body_tops))
                if p_body_bottoms:
                    bottom_margins_pt.append(min(p_body_bottoms))
                header_lines_by_page.append(p_headers)

                for ch in page.chars[:350]:
                    clean_f = _clean_font_name(str(ch.get("fontname") or ""))
                    sz = round(float(ch.get("size") or 0.0), 1)
                    if clean_f and 9.5 <= sz <= 16.0:
                        font_counts[(clean_f, sz)] += 1

            # Determine masthead ONLY from top header band (<80pt)
            if header_lines_by_page:
                first_h = header_lines_by_page[0]
                non_date_headers = [
                    h for h in first_h if not _DATE_ONLY_RE.fullmatch(h) and not _PAGE_NUM_RE.fullmatch(h)
                ]
                if non_date_headers:
                    cand = non_date_headers[0]
                    # Confirm repeated across >=2 pages OR sits right above a date line in header
                    repeated_across = sum(1 for phs in header_lines_by_page if cand in phs) >= 2
                    has_date_below = any(_DATE_ONLY_RE.fullmatch(h) for h in first_h)
                    if (repeated_across or has_date_below) and 3 <= len(cand) <= 55:
                        doc_masthead = cand
    except Exception:
        pass

    def _median(vals: list[float], default: float) -> float:
        if not vals:
            return default
        sv = sorted(vals)
        return sv[len(sv) // 2]

    top_in = round(max(0.75, min(1.35, _median(top_margins_pt, 79.2) / 72.0)), 2)
    bottom_in = round(max(0.70, min(1.30, _median(bottom_margins_pt, 72.0) / 72.0)), 2)
    left_in = round(max(0.45, min(1.4, _median(left_margins_pt, 56.6) / 72.0)), 2)
    right_in = round(max(0.45, min(1.4, _median(right_margins_pt, 56.6) / 72.0)), 2)
    header_in = round(max(0.30, min(0.85, _median(header_tops_pt, 35.0) / 72.0)), 2)
    footer_in = round(max(0.30, min(0.85, _median(footer_bottoms_pt, 35.4) / 72.0)), 2)
    is_a4 = abs(page_w_pt - 595.3) < 12.0 and abs(page_h_pt - 841.9) < 12.0
    is_letter = abs(page_w_pt - 612.0) < 12.0 and abs(page_h_pt - 792.0) < 12.0

    return {
        "font_counts": font_counts,
        "page_size": "A4" if is_a4 else ("Letter" if is_letter else "A4"),
        "page_width_in": round(page_w_pt / 72.0, 2),
        "page_height_in": round(page_h_pt / 72.0, 2),
        "top_in": top_in,
        "bottom_in": bottom_in,
        "left_in": left_in,
        "right_in": right_in,
        "header_in": header_in,
        "footer_in": footer_in,
        "has_page_numbers": has_page_numbers,
        "prose_lines_count": prose_lines_count,
        "body_alignment": "justify" if prose_lines_count >= 5 and justified_lines / max(1, prose_lines_count) >= 0.4 else "left",
        "body_color": body_colors.most_common(1)[0][0] if body_colors else "#000000",
        "heading_color": heading_colors.most_common(1)[0][0] if heading_colors else "#000000",
        "doc_masthead": doc_masthead,
        "doc_uses_konu": doc_uses_konu,
        "doc_title_alignment": doc_title_alignment,
        "doc_title_text": doc_title_text,
    }


def _inspect_docx_geometry(resolved: Path) -> dict[str, Any]:
    """Inspect .docx margins, fonts, alignment, and whether a 2-col metadata table appears at the top."""
    font_counts: Counter[tuple[str, float]] = Counter()
    has_metadata_table = False
    justified_paras = 0
    total_prose_paras = 0
    title_alignment: str | None = None
    page_w_in = 8.27
    page_h_in = 11.69
    top_in = 0.95
    bottom_in = 0.85
    left_in = 0.79
    right_in = 0.79
    header_in = 0.47
    footer_in = 0.49
    heading_color = "#000000"

    try:
        docx_obj = Document(str(resolved))
        if docx_obj.sections:
            sec = docx_obj.sections[0]
            if sec.page_width and sec.page_height:
                page_w_in = round(sec.page_width.inches, 2)
                page_h_in = round(sec.page_height.inches, 2)
            if sec.top_margin:
                top_in = round(max(0.5, min(1.5, sec.top_margin.inches)), 2)
            if sec.bottom_margin:
                bottom_in = round(max(0.5, min(1.5, sec.bottom_margin.inches)), 2)
            if sec.left_margin:
                left_in = round(max(0.45, min(1.4, sec.left_margin.inches)), 2)
            if sec.right_margin:
                right_in = round(max(0.45, min(1.4, sec.right_margin.inches)), 2)
            if sec.header_distance:
                header_in = round(max(0.3, min(0.85, sec.header_distance.inches)), 2)
            if sec.footer_distance:
                footer_in = round(max(0.3, min(0.85, sec.footer_distance.inches)), 2)

        # Only treat a table as a metadata header box if a 2-column compact table appears at the very top
        body_children = [el for el in docx_obj.element.body if el.tag.endswith(("}p", "}tbl"))]
        tbl_idx_map = {tbl._element: tbl for tbl in docx_obj.tables}
        p_idx_map = {p._element: p for p in docx_obj.paragraphs}
        prior_prose_chars = 0
        for el in body_children[:5]:
            if el.tag.endswith("}p"):
                p_obj = p_idx_map.get(el)
                if p_obj is not None:
                    prior_prose_chars += len(p_obj.text.strip())
            elif el.tag.endswith("}tbl"):
                tbl = tbl_idx_map.get(el)
                if tbl is not None and len(tbl.columns) == 2 and len(tbl.rows) <= 6 and prior_prose_chars < 260:
                    has_metadata_table = True
                break

        for idx, p in enumerate(docx_obj.paragraphs[:30]):
            txt = p.text.strip()
            is_title_cand = (
                idx < 5
                and txt
                and len(txt) <= 85
                and not txt.endswith((".", ","))
                and not _DATE_ONLY_RE.fullmatch(txt)
                and not _PAGE_NUM_RE.fullmatch(txt)
                and p.alignment != WD_ALIGN_PARAGRAPH.RIGHT
            )
            if is_title_cand and title_alignment is None:
                title_alignment = "center" if p.alignment == WD_ALIGN_PARAGRAPH.CENTER else "left"
            if len(txt) >= 60:
                total_prose_paras += 1
                if p.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY:
                    justified_paras += 1
            for run in p.runs:
                fn = (run.font.name or "").strip() if run.font else ""
                sz = round(run.font.size.pt, 1) if run.font and run.font.size else 0.0
                if fn and sz:
                    font_counts[(fn, sz)] += len(run.text)
                if idx < 5 and is_title_cand and run.bold and run.font and run.font.color and run.font.color.rgb:
                    heading_color = f"#{run.font.color.rgb}"
    except Exception:
        pass

    is_a4 = abs(page_w_in - 8.27) < 0.2 and abs(page_h_in - 11.69) < 0.2
    return {
        "font_counts": font_counts,
        "has_metadata_table": has_metadata_table,
        "body_alignment": "justify" if total_prose_paras > 0 and justified_paras / total_prose_paras >= 0.5 else "left",
        "title_alignment": title_alignment,
        "page_size": "A4" if is_a4 else "Letter",
        "page_width_in": page_w_in,
        "page_height_in": page_h_in,
        "top_in": top_in,
        "bottom_in": bottom_in,
        "left_in": left_in,
        "right_in": right_in,
        "header_in": header_in,
        "footer_in": footer_in,
        "heading_color": heading_color,
    }


def _detect_layout_dna(
    guard: WorkspaceGuard,
    docs: list[dict[str, Any]],
    corpus_texts: list[str],
    doc_heads_per_doc: list[list[str]],
) -> tuple[dict[str, Any], set[str]]:
    """Analyze visual formatting, multi-variant openings, geometry, and structure across uploaded documents."""
    font_counts: Counter[tuple[str, float]] = Counter()
    has_docx_metadata_table = False
    sample_openings: list[dict[str, str]] = []
    variants_by_id: dict[str, dict[str, Any]] = {}
    excluded_titles_and_mastheads: set[str] = set()

    pdf_geoms: list[dict[str, Any]] = []
    docx_geoms: list[dict[str, Any]] = []

    for idx, doc_meta in enumerate(docs):
        resolved = guard.resolve_inside(str(doc_meta["rel_path"]))
        ext = resolved.suffix.lower()
        raw_text = corpus_texts[idx] if idx < len(corpus_texts) else ""

        pdf_info: dict[str, Any] = {}
        docx_info: dict[str, Any] = {}
        if ext == ".pdf":
            pdf_info = _inspect_pdf_geometry(resolved)
            pdf_geoms.append(pdf_info)
            font_counts.update(pdf_info["font_counts"])
            if pdf_info.get("doc_masthead"):
                excluded_titles_and_mastheads.add(pdf_info["doc_masthead"])
            if pdf_info.get("doc_title_text"):
                excluded_titles_and_mastheads.add(pdf_info["doc_title_text"])
        elif ext == ".docx":
            docx_info = _inspect_docx_geometry(resolved)
            docx_geoms.append(docx_info)
            font_counts.update(docx_info["font_counts"])
            if docx_info.get("has_metadata_table"):
                has_docx_metadata_table = True

        # Clean opening excerpt (strip page numbers and table noise)
        clean_lines = [
            ln.strip()
            for ln in raw_text.splitlines()
            if ln.strip() and not _PAGE_NUM_RE.fullmatch(ln.strip()) and not ln.strip().startswith("[Tablo ")
        ]
        opening_excerpt = "\n".join(clean_lines[:10])[:950]
        if opening_excerpt:
            sample_openings.append({"filename": str(doc_meta["filename"]), "opening": opening_excerpt})

        # Per-document variant classification
        doc_uses_konu = bool(
            pdf_info.get("doc_uses_konu")
            or re.search(r"^(?:Konu|Subject)\s*:", "\n".join(clean_lines[:8]), re.IGNORECASE | re.MULTILINE)
        )
        doc_bullet_lines = sum(1 for ln in clean_lines if re.match(r"^(?:[•\-\*]|\d+[.)])\s+", ln))
        doc_uses_bullets = (doc_bullet_lines / max(1, len(clean_lines))) >= 0.12
        doc_has_meta = bool(docx_info.get("has_metadata_table", False))

        # Per-doc masthead: only from PDF header band or explicit top brand label immediately preceding date/Konu
        doc_masthead = str(pdf_info.get("doc_masthead") or "")
        if not doc_masthead and len(clean_lines) >= 2:
            l0, l1 = clean_lines[0], clean_lines[1]
            if (
                3 <= len(l0) <= 55
                and not l0.endswith(".")
                and not _DATE_ONLY_RE.fullmatch(l0)
                and not _KONU_PREFIX_RE.match(l0)
                and (_DATE_ONLY_RE.fullmatch(l1) or _KONU_PREFIX_RE.match(l1))
                and doc_uses_konu
            ):
                doc_masthead = l0
                excluded_titles_and_mastheads.add(l0)

        # Infer title alignment for non-PDF when needed
        doc_title_alignment = str(
            pdf_info.get("doc_title_alignment")
            or docx_info.get("title_alignment")
            or ("left" if doc_uses_konu else "center")
        )
        doc_body_alignment = str(
            pdf_info.get("body_alignment")
            or docx_info.get("body_alignment")
            or "justify"
        )

        # Count real prose subheadings in this doc (excluding masthead, title, Konu, chart captions)
        doc_heads = [
            h
            for h in (doc_heads_per_doc[idx] if idx < len(doc_heads_per_doc) else [])
            if h not in excluded_titles_and_mastheads and not _KONU_PREFIX_RE.match(h)
        ]
        if len(doc_heads) == 0:
            sub_expected = "0"
        elif len(doc_heads) == 1:
            sub_expected = "0-1"
        else:
            sub_expected = "1-2"

        if doc_uses_bullets or doc_has_meta:
            variant_id = "structured_brief"
            variant_label = "Yapılandırılmış Yönetici Özeti"
        elif doc_uses_konu:
            variant_id = "memo_konu"
            variant_label = "Kurumsal Not (Masthead + Konu:)"
        else:
            variant_id = "titled_essay"
            variant_label = "Başlıklı Makro Görünüm Yazısı"

        variant_entry = {
            "variant_id": variant_id,
            "label": variant_label,
            "masthead": doc_masthead if variant_id == "memo_konu" else "",
            "uses_konu_line": doc_uses_konu,
            "title_alignment": doc_title_alignment,
            "body_alignment": doc_body_alignment,
            "subheadings_expected": sub_expected,
            "opening_sample": opening_excerpt[:750],
            "source_filename": str(doc_meta["filename"]),
        }
        if variant_id not in variants_by_id:
            variants_by_id[variant_id] = variant_entry
        elif not variants_by_id[variant_id].get("masthead") and variant_entry["masthead"]:
            variants_by_id[variant_id] = variant_entry

    dom_font, dom_size = ("Calibri", 11.0)
    if font_counts:
        (dom_font, dom_size), _ = font_counts.most_common(1)[0]

    combined = "\n".join(corpus_texts)
    non_empty_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]

    dot_dates = len(re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", combined[:3000]))
    iso_dates = len(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", combined[:3000]))
    date_style = "dd.mm.yyyy" if dot_dates >= iso_dates else "yyyy-mm-dd"

    variants = list(variants_by_id.values())
    uses_konu_line = any(v["uses_konu_line"] for v in variants) or bool(
        re.search(r"^(?:Konu|Subject)\s*:", combined, re.IGNORECASE | re.MULTILINE)
    )
    memo_mastheads = [v["masthead"] for v in variants if v["variant_id"] == "memo_konu" and v.get("masthead")]
    masthead = memo_mastheads[0] if memo_mastheads else ""

    bullet_lines = sum(1 for ln in non_empty_lines if re.match(r"^(?:[•\-\*]|\d+[.)])\s+", ln))
    bullet_ratio = bullet_lines / max(1, len(non_empty_lines))
    uses_bullet_lists = bullet_ratio >= 0.12

    all_heads = [h for hs in doc_heads_per_doc for h in hs if h not in excluded_titles_and_mastheads]
    numbered_headings = sum(1 for h in all_heads if re.match(r"^\d+[\.\)]\s+", h))
    uses_numbered_headings = numbered_headings >= 2

    narrative_mode = "structured_brief" if (uses_bullet_lists or has_docx_metadata_table) else "prose_essay"

    # Shared geometry (prefer PDF measurements if available, else DOCX, else A4 defaults)
    if pdf_geoms:
        page_size = pdf_geoms[0]["page_size"]
        page_w_in = pdf_geoms[0]["page_width_in"]
        page_h_in = pdf_geoms[0]["page_height_in"]
        top_in = round(sum(g["top_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        bottom_in = round(sum(g["bottom_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        left_in = round(sum(g["left_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        right_in = round(sum(g["right_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        header_in = round(sum(g["header_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        footer_in = round(sum(g["footer_in"] for g in pdf_geoms) / len(pdf_geoms), 2)
        has_page_numbers = any(g["has_page_numbers"] for g in pdf_geoms)
        rich_pdf = max(pdf_geoms, key=lambda g: g.get("prose_lines_count", 0))
        body_alignment = rich_pdf["body_alignment"]
        heading_color = rich_pdf["heading_color"]
        body_color = rich_pdf["body_color"]
    elif docx_geoms:
        page_size = docx_geoms[0]["page_size"]
        page_w_in = docx_geoms[0]["page_width_in"]
        page_h_in = docx_geoms[0]["page_height_in"]
        top_in = round(sum(g["top_in"] for g in docx_geoms) / len(docx_geoms), 2)
        bottom_in = round(sum(g["bottom_in"] for g in docx_geoms) / len(docx_geoms), 2)
        left_in = round(sum(g["left_in"] for g in docx_geoms) / len(docx_geoms), 2)
        right_in = round(sum(g["right_in"] for g in docx_geoms) / len(docx_geoms), 2)
        header_in = round(sum(g["header_in"] for g in docx_geoms) / len(docx_geoms), 2)
        footer_in = round(sum(g["footer_in"] for g in docx_geoms) / len(docx_geoms), 2)
        has_page_numbers = False
        body_alignment = docx_geoms[0]["body_alignment"]
        heading_color = docx_geoms[0]["heading_color"]
        body_color = "#000000"
    else:
        page_size, page_w_in, page_h_in = "A4", 8.27, 11.69
        top_in, bottom_in, left_in, right_in, header_in, footer_in = 0.95, 0.85, 0.79, 0.79, 0.47, 0.49
        has_page_numbers = False
        body_alignment = "justify"
        heading_color = "#000000"
        body_color = "#000000"

    layout_dna = {
        "font_name": dom_font,
        "font_size_pt": dom_size,
        "date_style": date_style,
        "uses_konu_line": uses_konu_line,
        "masthead": masthead,
        "uses_numbered_headings": uses_numbered_headings,
        "uses_bullet_lists": uses_bullet_lists,
        "has_metadata_table": has_docx_metadata_table,
        "narrative_mode": narrative_mode,
        "page_size": page_size,
        "page_width_in": page_w_in,
        "page_height_in": page_h_in,
        "margins_in": {
            "top": top_in,
            "bottom": bottom_in,
            "left": left_in,
            "right": right_in,
            "header": header_in,
            "footer": footer_in,
        },
        "heading_color": heading_color,
        "body_color": body_color,
        "body_alignment": body_alignment,
        "has_page_numbers": has_page_numbers,
        "variants": variants,
        "sample_openings": sample_openings[:3],
    }
    return layout_dna, excluded_titles_and_mastheads


def _select_varied_verb_endings(combined_text: str, *, is_en: bool, limit: int = 8) -> tuple[list[str], float]:
    """Extract varied verb endings across ending families (avoiding -mektedir monotony)."""
    matches = list(_VERB_ENDINGS_RE.finditer(combined_text))
    counts = Counter(m.group(0).lower() for m in matches)
    if not counts:
        defaults = (
            ["is projected", "is assessed", "is expected", "is monitored"]
            if is_en
            else ["değerlendirilmektedir", "izlenmektedir", "değişmiştir", "görülebilir"]
        )
        return defaults, 0.0

    families: dict[str, list[tuple[str, int]]] = {
        "mis": [],
        "mek": [],
        "meli": [],
        "abil": [],
        "ecek": [],
    }
    for word, cnt in counts.most_common():
        if word.endswith(("miştir", "mıştır", "muştur", "müştür", "miştirler", "mıştırlar")):
            families["mis"].append((word, cnt))
        elif word.endswith(("malıdır", "melidir", "malıdırlar", "melidirler")):
            families["meli"].append((word, cnt))
        elif word.endswith(("abilir", "ebilir", "abilmektedir", "ebilmektedir")):
            families["abil"].append((word, cnt))
        elif word.endswith(("acaktır", "ecektir", "acağı", "eceği")):
            families["ecek"].append((word, cnt))
        else:
            families["mek"].append((word, cnt))

    selected: list[str] = []
    idx = 0
    order = ["mis", "mek", "abil", "meli", "ecek"]
    while len(selected) < limit:
        progressed = False
        for fam in order:
            items = families[fam]
            if idx < len(items) and len(selected) < limit:
                w = items[idx][0]
                if w not in selected:
                    selected.append(w)
                    progressed = True
        if not progressed:
            break
        idx += 1

    return selected, float(len(matches))


def analyze_company_voice(guard: WorkspaceGuard, profile_manager: ProfileManager, company_id: str) -> dict[str, Any]:
    """Scan all training documents for `company_id` and build `knowledge/voice_dna.json`."""
    company_id = CompanyProfile.validate_slug(company_id)
    profile = profile_manager.get_profile(company_id)
    is_en = profile.language == "en"
    docs = profile_manager.list_training_documents(company_id)
    corpus_texts: list[str] = []
    doc_heads_per_doc: list[list[str]] = []

    for doc_meta in docs:
        rel_path = str(doc_meta["rel_path"])
        resolved = guard.resolve_inside(rel_path)
        text = extract_text_from_local_file(guard, resolved, max_chars=120000)
        if text.strip():
            corpus_texts.append(text)
        else:
            corpus_texts.append("")

        doc_heads: list[str] = []
        if resolved.suffix.lower() == ".docx":
            try:
                docx_obj = Document(str(resolved))
                for p in docx_obj.paragraphs:
                    style_name = (p.style.name or "").lower() if p.style else ""
                    txt = p.text.strip()
                    if not txt or len(txt) > 90:
                        continue
                    if "heading" in style_name or "başlık" in style_name or (len(txt.split()) <= 7 and txt.istitle()):
                        if txt not in doc_heads:
                            doc_heads.append(txt)
            except Exception:
                pass
        elif text.strip():
            clean_lines = filter_prose_lines(text, keep_headings=True)
            for idx_ln, s in enumerate(clean_lines):
                if (
                    not s
                    or len(s) > 70
                    or s.endswith((".", ",", ";", ":"))
                    or re.match(r"^[\d\-\.\s,/]+$", s)
                    or _KONU_PREFIX_RE.match(s)
                ):
                    continue
                if 2 <= len(s.split()) <= 6 and s[0].isupper():
                    # Confirm the next non-empty line is actual prose (>=45 chars or ends with sentence punct)
                    next_ln = next((clean_lines[j] for j in range(idx_ln + 1, len(clean_lines)) if clean_lines[j]), "")
                    if len(next_ln) >= 45 or next_ln.endswith((".", "!", "?")):
                        if s not in doc_heads:
                            doc_heads.append(s)
        doc_heads_per_doc.append(doc_heads)

    layout_dna, excluded_titles = _detect_layout_dna(guard, docs, corpus_texts, doc_heads_per_doc)

    # Filter chart/axis/table noise before computing voice metrics
    cleaned_by_doc: list[str] = []
    cleaned_docs: list[str] = []
    for raw in corpus_texts:
        if not raw.strip():
            cleaned_by_doc.append("")
            continue
        c_txt = filter_prose_text(raw, exclude_titles=excluded_titles)
        effective = c_txt if c_txt.strip() else raw
        cleaned_by_doc.append(effective)
        cleaned_docs.append(effective)

    # Measure page depth, target word count, and visual brand/chart colors
    doc_paths = [guard.resolve_inside(str(d["rel_path"])) for d in docs]
    doc_pages: list[int] = []
    doc_word_counts: list[int] = []
    for idx, p in enumerate(doc_paths):
        c_txt = cleaned_by_doc[idx] if idx < len(cleaned_by_doc) else ""
        w_cnt = len(c_txt.split())
        if w_cnt > 0:
            doc_word_counts.append(w_cnt)
        if p.suffix.lower() == ".pdf" and p.exists():
            try:
                p_cnt = len(PdfReader(str(p)).pages)
                doc_pages.append(max(1, p_cnt))
            except Exception:
                doc_pages.append(max(1, round(w_cnt / 380)) if w_cnt else 1)
        else:
            doc_pages.append(max(1, round(w_cnt / 380)) if w_cnt else 1)

    target_pages = max(1, round(sum(doc_pages) / len(doc_pages))) if doc_pages else 1
    target_word_count = round(sum(doc_word_counts) / len(doc_word_counts)) if doc_word_counts else 0
    logo_bytes = _extract_primary_logo_bytes(doc_paths)
    extracted_colors = _extract_brand_colors_from_pdf_and_image(doc_paths, logo_bytes=logo_bytes)
    layout_dna["target_pages"] = target_pages
    layout_dna["target_word_count"] = target_word_count
    layout_dna["colors"] = extracted_colors

    clean_combined = "\n\n".join(cleaned_docs)
    sentences = _extract_prose_sentences(clean_combined)

    if sentences:
        lengths = sorted(len(s.split()) for s in sentences)
        if len(lengths) >= 10:
            trim_k = max(1, len(lengths) // 10)
            trimmed = lengths[trim_k:-trim_k]
            avg_len = round(sum(trimmed) / len(trimmed), 1)
        elif len(lengths) >= 5:
            avg_len = float(lengths[len(lengths) // 2])
        else:
            avg_len = round(sum(lengths) / len(lengths), 1)
    else:
        avg_len = 0.0

    preferred_endings, verb_match_count = _select_varied_verb_endings(clean_combined, is_en=is_en, limit=8)

    bigram_counts: Counter[str] = Counter()
    for sent in sentences:
        words = [w for w in _tokenize_words(sent) if w not in _TR_STOPWORDS and len(w) >= 3]
        for idx in range(len(words) - 1):
            bigram_counts[f"{words[idx]} {words[idx + 1]}"] += 1

    recurring_phrases = [phrase for phrase, count in bigram_counts.most_common(25) if count >= 2][:12]
    if not recurring_phrases:
        recurring_phrases = [phrase for phrase, _ in bigram_counts.most_common(10)]

    word_pct_count = len(re.findall(r"\byüzde\s+\d+(?:[.,]\d+)?\b", clean_combined, re.IGNORECASE))
    tr_pct_count = len(re.findall(r"%\s*[-+]?\d+(?:,\d+)?", clean_combined))
    intl_pct_count = len(re.findall(r"[-+]?\d+(?:\.\d+)?\s*%", clean_combined))
    tr_dec_count = len(re.findall(r"\b\d+,\d+\b", clean_combined))
    en_dec_count = len(re.findall(r"\b\d+\.\d+\b", clean_combined))

    if is_en:
        number_format = (
            "%14,2 (Comma decimal format)"
            if tr_pct_count > intl_pct_count and tr_pct_count > 0
            else "14.2% (International format)"
        )
    else:
        if tr_pct_count > 0 and tr_pct_count >= intl_pct_count and tr_pct_count >= word_pct_count:
            number_format = "%14,2 (Türkçe virgüllü format)"
        elif word_pct_count > 0 and word_pct_count >= intl_pct_count:
            number_format = "yüzde 90 / %14,2 (Sözel 'yüzde' ve Türkçe virgüllü format)"
        elif intl_pct_count > tr_pct_count and intl_pct_count > word_pct_count:
            number_format = "14.2% (Noktalı format)"
        elif tr_dec_count > en_dec_count:
            number_format = "%14,2 (Türkçe virgüllü format)"
        elif en_dec_count > tr_dec_count:
            number_format = "14.2% (Noktalı format)"
        else:
            number_format = "%14,2 (Türkçe virgüllü format)"

    passive_ratio = round(verb_match_count / max(1, len(sentences)), 2)
    if not docs:
        tone = (
            "No company documents uploaded yet (Default Corporate English)"
            if is_en
            else "Henüz şirket dokümanı yüklenmedi (Varsayılan Kurumsal Türkçe)"
        )
    elif passive_ratio >= 0.45:
        tone = "Formal Executive / Analytical Corporate Style" if is_en else "Resmi Üst Yönetim / Edilgen Kurumsal Türkçe"
    elif avg_len >= 18:
        tone = (
            "Detailed Macroeconomic Research & Institutional Assessment Style"
            if is_en
            else "Detaylı Makroekonomik Araştırma ve Kurumsal Değerlendirme Dili"
        )
    else:
        tone = (
            "Concise, Decision-Oriented Executive Summary Style"
            if is_en
            else "Kısa, Net ve Karar Odaklı İcra Özeti Türkçesi"
        )

    detected_headings: list[str] = []
    for hs in doc_heads_per_doc:
        for h in hs:
            if h not in excluded_titles and h not in detected_headings:
                detected_headings.append(h)

    headings = detected_headings[:10] or (
        ["Market Dynamics", "Policy & Macro Outlook"] if is_en else ["Piyasa Göstergeleri ve Değerlendirme"]
    )

    narrative_desc = (
        "akıcı insan yazımı düz yazı paragrafları (madde işaretsiz / tablosuz)"
        if layout_dna["narrative_mode"] == "prose_essay"
        else "yapılandırılmış yönetici özeti ve göstergeler"
    )
    if is_en:
        style_rules_prompt = (
            f"Company Tone: {tone}. Style mode: {layout_dna['narrative_mode']}. "
            f"Target average sentence length ~{avg_len or 18} words. "
            f"Preferred phrasing/endings: {', '.join(preferred_endings[:6])}. "
            f"Number format standard: {number_format}. "
            + (f"Recurring company phrases: {', '.join(recurring_phrases[:8])}." if recurring_phrases else "")
        )
    else:
        style_rules_prompt = (
            f"Şirket Tonu: {tone}. Format biçimi: {narrative_desc}. "
            f"Ortalama cümle uzunluğu ~{avg_len or 18} kelime olmalı. "
            f"Tercih edilen fiil/son ek çeşitliliği: {', '.join(preferred_endings[:6])}. "
            f"Sayısal yazım standardı: {number_format}. "
            + (f"Şirketin sık kullandığı ifadeler: {', '.join(recurring_phrases[:8])}." if recurring_phrases else "")
        )

    voice_dna: dict[str, Any] = {
        "company_id": company_id,
        "document_count": len(docs),
        "sentence_count": len(sentences),
        "avg_sentence_length": avg_len,
        "passive_ratio": passive_ratio,
        "tone": tone,
        "number_format": number_format,
        "preferred_endings": preferred_endings,
        "recurring_phrases": recurring_phrases,
        "typical_headings": headings,
        "layout_dna": layout_dna,
        "style_rules_prompt": style_rules_prompt,
        "last_trained_at": datetime.now(timezone.utc).isoformat(),
    }

    guard.write_text(
        f"profiles/{company_id}/knowledge/voice_dna.json",
        json.dumps(voice_dna, indent=2, ensure_ascii=False),
    )
    guard.audit("VOICE_TRAIN", f"Updated voice_dna.json for '{company_id}' from {len(docs)} docs")
    return voice_dna


def load_voice_dna(guard: WorkspaceGuard, company_id: str, *, language: str = "tr") -> dict[str, Any]:
    company_id = CompanyProfile.validate_slug(company_id)
    path = guard.resolve_inside(f"profiles/{company_id}/knowledge/voice_dna.json")
    default_layout = {
        "font_name": "Calibri",
        "font_size_pt": 11.0,
        "date_style": "dd.mm.yyyy",
        "uses_konu_line": False,
        "masthead": "",
        "uses_numbered_headings": False,
        "uses_bullet_lists": True,
        "has_metadata_table": True,
        "narrative_mode": "structured_brief",
        "page_size": "A4",
        "page_width_in": 8.27,
        "page_height_in": 11.69,
        "margins_in": {"top": 0.95, "bottom": 0.85, "left": 0.79, "right": 0.79, "header": 0.47, "footer": 0.49},
        "heading_color": "#000000",
        "body_color": "#000000",
        "body_alignment": "justify",
        "has_page_numbers": False,
        "target_pages": 1,
        "target_word_count": 0,
        "colors": {
            "primary": "#1B365D",
            "secondary": "#2B6CB0",
            "chart_palette": ["#156082", "#C8102E", "#2F5597", "#3B7D23", "#D97706"],
            "text": "#000000",
            "muted": "#595959",
            "table_frame": "#CBD5E1",
        },
        "variants": [],
        "sample_openings": [],
    }
    if not path.exists():
        is_en = language == "en"
        return {
            "company_id": company_id,
            "document_count": 0,
            "avg_sentence_length": 0.0,
            "tone": (
                "No company documents uploaded yet (Default Corporate English)"
                if is_en
                else "Henüz şirket dokümanı yüklenmedi (Varsayılan Kurumsal Türkçe)"
            ),
            "number_format": "14.2% (International format)" if is_en else "%14,2 (Türkçe virgüllü format)",
            "preferred_endings": (
                ["is projected", "is assessed", "is expected"]
                if is_en
                else ["öngörülmektedir", "değerlendirilmektedir", "beklenmektedir"]
            ),
            "recurring_phrases": [],
            "typical_headings": ["Market Overview"] if is_en else ["Piyasa Değerlendirmesi"],
            "layout_dna": default_layout,
            "style_rules_prompt": (
                "Use formal, concise, objective, data-driven corporate English."
                if is_en
                else "Resmi, net, ölçülü ve veriye dayalı kurumsal Türkçe kullan."
            ),
            "last_trained_at": None,
        }
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if "layout_dna" not in loaded:
        loaded["layout_dna"] = default_layout
    else:
        for k, v in default_layout.items():
            loaded["layout_dna"].setdefault(k, v)
    return loaded
