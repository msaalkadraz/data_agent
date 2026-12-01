"""Company-branded Word (.docx) renderer using docxtpl strictly jailed to WORKSPACE_ROOT."""

from __future__ import annotations

import io
import math
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor
from docxtpl import DocxTemplate
from jinja2 import Environment
from PIL import Image, ImageDraw, ImageFont

from macro_agent.profiles.manager import ProfileManager
from macro_agent.profiles.schema import CompanyProfile
from macro_agent.security.sandbox import WorkspaceGuard


def _bundled_template_path() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_tpl = Path(sys._MEIPASS) / "macro_agent" / "renderer" / "templates" / "default_template.docx"
        if frozen_tpl.exists():
            return frozen_tpl
    return Path(__file__).resolve().parent / "templates" / "default_template.docx"


def _load_pil_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "C:/Windows/Fonts/calibrib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "C:/Windows/Fonts/calibri.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _hex_tuple(hex_color: str, fallback: tuple[int, int, int] = (21, 96, 130)) -> tuple[int, int, int]:
    clean = str(hex_color or "").lstrip("#")
    if len(clean) != 6:
        return fallback
    try:
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except ValueError:
        return fallback


def _text_w(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        return float(len(text) * 7)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_w: float) -> str:
    if _text_w(draw, text, font) <= max_w:
        return text
    trimmed = text
    while len(trimmed) > 3 and _text_w(draw, trimmed + "...", font) > max_w:
        trimmed = trimmed[:-1]
    return (trimmed.rstrip() + "...") if len(trimmed) > 3 else trimmed


def _render_charts_panel_png(
    charts: list[dict[str, Any]],
    *,
    chart_palette: list[str] | None = None,
    frame_color: str = "#CBD5E1",
    text_color: str = "#000000",
    muted_color: str = "#595959",
) -> bytes | None:
    """Render 1-4 grounded comparison charts into a crisp 2x supersampled framed PNG panel using Pillow."""
    clean_charts: list[dict[str, Any]] = []
    for ch in charts or []:
        if not isinstance(ch, dict):
            continue
        labels = [str(lb).strip() for lb in (ch.get("labels") or [])]
        raw_series = ch.get("series") or []
        valid_series: list[dict[str, Any]] = []
        for s in raw_series:
            if not isinstance(s, dict):
                continue
            vals: list[float] = []
            for v in s.get("values") or []:
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                    vals = []
                    break
                vals.append(float(v))
            n_pts = min(len(labels), len(vals))
            if n_pts >= 2:
                valid_series.append({"name": str(s.get("name") or "").strip(), "values": vals[:n_pts]})
        if valid_series:
            min_len = min(len(s["values"]) for s in valid_series)
            clean_charts.append(
                {
                    "title": str(ch.get("title") or "").strip(),
                    "unit": str(ch.get("unit") or "").strip(),
                    "chart_type": "line" if str(ch.get("chart_type") or "").lower() == "line" else "bar",
                    "labels": labels[:min_len],
                    "series": [{**s, "values": s["values"][:min_len]} for s in valid_series],
                }
            )
        if len(clean_charts) >= 4:
            break

    if not clean_charts:
        return None

    scale = 2
    n_charts = len(clean_charts)
    cols = 1 if n_charts == 1 else 2
    rows = 1 if n_charts <= 2 else 2
    final_w = 960
    final_h = 500 if n_charts == 1 else (460 if n_charts == 2 else 860)
    W, H = final_w * scale, final_h * scale

    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    palette_hex = chart_palette or ["#156082", "#C8102E", "#2F5597", "#3B7D23", "#D97706"]
    palette_rgbs = [_hex_tuple(h) for h in palette_hex]
    border_rgb = _hex_tuple(frame_color, (203, 213, 225))
    txt_rgb = _hex_tuple(text_color, (0, 0, 0))
    mut_rgb = _hex_tuple(muted_color, (89, 89, 89))
    grid_rgb = (226, 232, 240)
    axis_rgb = (100, 116, 139)

    f_title = _load_pil_font(15 * scale, bold=True)
    f_sub = _load_pil_font(11 * scale, bold=False)
    f_tick = _load_pil_font(11 * scale, bold=False)
    f_val = _load_pil_font(10 * scale, bold=True)

    outer_pad = 12 * scale
    gap = 18 * scale
    cell_w = (W - 2 * outer_pad - (cols - 1) * gap) // cols
    cell_h = (H - 2 * outer_pad - (rows - 1) * gap) // rows

    for idx, ch in enumerate(clean_charts):
        r_idx = idx // cols
        c_idx = idx % cols
        px0 = outer_pad + c_idx * (cell_w + gap)
        py0 = outer_pad + r_idx * (cell_h + gap)
        px1 = px0 + cell_w
        py1 = py0 + cell_h

        # Crisp panel frame
        draw.rectangle([px0, py0, px1, py1], fill=(255, 255, 255), outline=border_rgb, width=2 * scale)

        # Title + unit (pixel-fitted inside panel width)
        in_x = px0 + 18 * scale
        cur_y = py0 + 14 * scale
        max_title_w = max(80.0, float(px1 - in_x - 16 * scale))
        title_txt = _fit_text(draw, ch["title"] or f"Chart {idx + 1}", f_title, max_title_w)
        draw.text((in_x, cur_y), title_txt, fill=txt_rgb, font=f_title)
        cur_y += 22 * scale
        if ch["unit"]:
            unit_txt = _fit_text(draw, f"({ch['unit']})", f_sub, max_title_w)
            draw.text((in_x, cur_y), unit_txt, fill=mut_rgb, font=f_sub)
            cur_y += 16 * scale

        # Legend if named series (pixel-measured & wrapped cleanly)
        named_series = [s for s in ch["series"] if s["name"]]
        if named_series and (len(named_series) > 1 or named_series[0]["name"]):
            lx = float(in_x)
            legend_rows = 1
            for s_idx, s in enumerate(ch["series"]):
                s_col = palette_rgbs[s_idx % len(palette_rgbs)]
                lbl = _fit_text(draw, s["name"] or f"S{s_idx + 1}", f_sub, max(80.0, max_title_w * 0.48))
                item_w = 18 * scale + _text_w(draw, lbl, f_sub) + 14 * scale
                if lx > in_x and lx + item_w > px1 - 16 * scale:
                    if legend_rows >= 2:
                        break
                    lx = float(in_x)
                    cur_y += 17 * scale
                    legend_rows += 1
                draw.rectangle([lx, cur_y + 3 * scale, lx + 12 * scale, cur_y + 13 * scale], fill=s_col)
                draw.text((lx + 16 * scale, cur_y), lbl, fill=mut_rgb, font=f_sub)
                lx += item_w
            cur_y += 20 * scale

        all_vals = [v for s in ch["series"] for v in s["values"]]
        v_min = min(all_vals)
        v_max = max(all_vals)
        if ch["chart_type"] == "bar":
            v_min = min(0.0, v_min)
            v_max = max(0.0, v_max)
        span = v_max - v_min
        if span < 1e-9:
            pad_v = max(1.0, abs(v_max) * 0.2)
            v_min -= pad_v
            v_max += pad_v
        else:
            if ch["chart_type"] == "line":
                v_min -= span * 0.12
                v_max += span * 0.16
            else:
                if v_min < 0:
                    v_min -= span * 0.12
                v_max += span * 0.16

        y_ticks: list[tuple[float, str]] = []
        max_tick_w = 24.0 * scale
        for t_i in range(5):
            tv = v_min + (v_max - v_min) * (t_i / 4.0)
            tick_lbl = f"{tv:.1f}" if abs(v_max - v_min) < 10 and not tv.is_integer() else f"{tv:g}"
            if len(tick_lbl) > 8:
                tick_lbl = f"{tv:.0f}"
            y_ticks.append((tv, tick_lbl))
            max_tick_w = max(max_tick_w, _text_w(draw, tick_lbl, f_tick))

        plot_x0 = max(px0 + 48 * scale, px0 + 16 * scale + int(max_tick_w) + 8 * scale)
        plot_x1 = px1 - 22 * scale
        plot_y0 = cur_y + 10 * scale
        plot_y1 = py1 - 44 * scale
        if plot_y1 <= plot_y0 + 40 or plot_x1 <= plot_x0 + 60:
            continue

        def _y_pos(val: float) -> float:
            ratio = (val - v_min) / max(1e-9, v_max - v_min)
            return plot_y1 - ratio * (plot_y1 - plot_y0)

        # Horizontal gridlines & right-aligned Y ticks
        for tv, tick_lbl in y_ticks:
            ty = _y_pos(tv)
            draw.line([(plot_x0, ty), (plot_x1, ty)], fill=grid_rgb, width=scale)
            tw = _text_w(draw, tick_lbl, f_tick)
            draw.text((plot_x0 - 6 * scale - tw, ty - 7 * scale), tick_lbl, fill=mut_rgb, font=f_tick)

        # Zero/base axis line
        zero_y = _y_pos(0.0) if v_min <= 0.0 <= v_max else plot_y1
        draw.line([(plot_x0, zero_y), (plot_x1, zero_y)], fill=axis_rgb, width=scale)
        draw.line([(plot_x0, plot_y0), (plot_x0, plot_y1)], fill=axis_rgb, width=scale)

        labels = ch["labels"]
        n_cats = len(labels)
        plot_w = plot_x1 - plot_x0
        step_x = plot_w / max(1, n_cats)

        if ch["chart_type"] == "line":
            xs = [plot_x0 + (i + 0.5) * step_x for i in range(n_cats)]
            for s_idx, s in enumerate(ch["series"]):
                s_col = palette_rgbs[s_idx % len(palette_rgbs)]
                pts = [(xs[i], _y_pos(s["values"][i])) for i in range(n_cats)]
                if len(pts) >= 2:
                    draw.line(pts, fill=s_col, width=3 * scale)
                for i, (cx, cy) in enumerate(pts):
                    r = 4 * scale
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=s_col, outline=(255, 255, 255), width=scale)
                    if n_cats <= 8 and len(ch["series"]) <= 2:
                        v_txt = f"{s['values'][i]:g}"
                        vw = _text_w(draw, v_txt, f_val)
                        lbl_y = max(float(plot_y0), cy - 17 * scale)
                        draw.text((cx - vw / 2.0, lbl_y), v_txt, fill=txt_rgb, font=f_val)
        else:
            n_ser = len(ch["series"])
            group_w = step_x * 0.72
            bar_gap = 3 * scale
            bar_w = max(6 * scale, (group_w - bar_gap * (n_ser - 1)) / max(1, n_ser))
            total_bars = n_cats * n_ser
            for i in range(n_cats):
                gx0 = plot_x0 + (i + 0.5) * step_x - group_w / 2.0
                for s_idx, s in enumerate(ch["series"]):
                    s_col = palette_rgbs[s_idx % len(palette_rgbs)]
                    val = s["values"][i]
                    bx0 = gx0 + s_idx * (bar_w + bar_gap)
                    bx1 = bx0 + bar_w
                    vy = _y_pos(val)
                    top_y = min(vy, zero_y)
                    bot_y = max(vy, zero_y)
                    if bot_y - top_y < 2 * scale:
                        top_y = bot_y - 2 * scale
                    draw.rectangle([bx0, top_y, bx1, bot_y], fill=s_col)
                    if total_bars <= 12:
                        v_txt = f"{val:g}"
                        vw = _text_w(draw, v_txt, f_val)
                        lbl_y = max(float(plot_y0), top_y - 14 * scale) if val >= 0 else min(float(plot_y1 - 12 * scale), bot_y + 3 * scale)
                        draw.text(((bx0 + bx1) / 2.0 - vw / 2.0, lbl_y), v_txt, fill=txt_rgb, font=f_val)

        # X-axis category labels (centered cleanly under each slot)
        max_lbl_len = 13 if n_cats <= 5 else (9 if n_cats <= 8 else 6)
        for i, raw_lbl in enumerate(labels):
            cx = plot_x0 + (i + 0.5) * step_x
            short_lbl = raw_lbl if len(raw_lbl) <= max_lbl_len else raw_lbl[: max_lbl_len - 1] + "."
            lw = _text_w(draw, short_lbl, f_tick)
            draw.text((cx - lw / 2.0, plot_y1 + 8 * scale), short_lbl, fill=mut_rgb, font=f_tick)

    final_img = img.resize((final_w, final_h), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    final_img.save(out, format="PNG")
    return out.getvalue()


def _hex_to_rgb(hex_color: str) -> RGBColor:
    clean = hex_color.lstrip("#")
    if len(clean) != 6:
        clean = "000000"
    try:
        return RGBColor(int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except ValueError:
        return RGBColor(0x00, 0x00, 0x00)


def _set_cell_shading(cell: Any, hex_color: str) -> None:
    clean = hex_color.lstrip("#")
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{clean}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_paragraph_bottom_border(paragraph: Any, hex_color: str) -> None:
    clean = hex_color.lstrip("#")
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "12")
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), clean)
    pBdr.append(bottom)
    pPr.append(pBdr)


def _set_borderless_table(table: Any) -> None:
    """Remove all borders and zero horizontal cell padding on a Word table."""
    tblPr = table._tbl.tblPr
    for existing in tblPr.findall(qn("w:tblBorders")):
        tblPr.remove(existing)
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:left w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:bottom w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:right w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:insideH w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:insideV w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        "</w:tblBorders>"
    )
    tbl_look = tblPr.find(qn("w:tblLook"))
    if tbl_look is not None:
        tbl_look.addprevious(borders)
    else:
        tblPr.append(borders)
    for existing_mar in tblPr.findall(qn("w:tblCellMar")):
        tblPr.remove(existing_mar)
    cell_mar = parse_xml(
        f'<w:tblCellMar {nsdecls("w")}>'
        '<w:top w:w="0" w:type="dxa"/>'
        '<w:left w:w="0" w:type="dxa"/>'
        '<w:bottom w:w="0" w:type="dxa"/>'
        '<w:right w:w="0" w:type="dxa"/>'
        "</w:tblCellMar>"
    )
    tbl_look = tblPr.find(qn("w:tblLook"))
    if tbl_look is not None:
        tbl_look.addprevious(cell_mar)
    else:
        tblPr.append(cell_mar)


def _append_xml_field(
    paragraph: Any,
    field_name: str,
    *,
    font_name: str,
    font_size: float,
    bold: bool = True,
    color_rgb: RGBColor = RGBColor(0x00, 0x00, 0x00),
) -> None:
    """Append a native Word XML field (e.g., PAGE or NUMPAGES) with full run styling."""

    def _styled_run(text: str = "") -> Any:
        r = paragraph.add_run(text)
        r.bold = bold
        r.font.name = font_name
        r.font.size = Pt(font_size)
        r.font.color.rgb = color_rgb
        return r

    r_begin = _styled_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    r_begin._r.append(fld_begin)

    r_instr = _styled_run()
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_name} "
    r_instr._r.append(instr)

    r_sep = _styled_run()
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    r_sep._r.append(fld_sep)

    _styled_run("1")

    r_end = _styled_run()
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    r_end._r.append(fld_end)


def build_default_template_docx(
    dest_path: Path,
    brand_color: str = "#1B365D",
    secondary_color: str = "#2B6CB0",
    language: str = "tr",
) -> Path:
    """Create a clean corporate Turkish/English docxtpl template with Jinja2 placeholders."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    is_en = language == "en"

    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(10.5)
    normal_style.font.color.rgb = RGBColor(0x1F, 0x29, 0x37)

    # Top brand banner paragraph
    banner = doc.add_paragraph()
    r_company = banner.add_run("{{ company_name }}")
    r_company.bold = True
    r_company.font.size = Pt(11)
    r_company.font.color.rgb = _hex_to_rgb(brand_color)
    r_sector = banner.add_run("  |  {{ company_sector }}")
    r_sector.font.size = Pt(9.5)
    r_sector.font.color.rgb = _hex_to_rgb(secondary_color)
    _set_paragraph_bottom_border(banner, brand_color)

    # Main report title
    title_p = doc.add_paragraph()
    title_p.paragraph_format.space_before = Pt(10)
    title_p.paragraph_format.space_after = Pt(4)
    r_title = title_p.add_run("{{ report_title }}")
    r_title.bold = True
    r_title.font.size = Pt(18)
    r_title.font.color.rgb = _hex_to_rgb(brand_color)

    # Metadata subtitle box
    meta_table = doc.add_table(rows=2, cols=2)
    meta_table.autofit = True
    pairs = (
        [
            ("Source Institution: {{ source_name }}", "Report Date: {{ generated_at }}"),
            ("Financial Pillars: {{ pillars_label }}", "Published Date: {{ source_date }}"),
        ]
        if is_en
        else [
            ("Kaynak Kurum: {{ source_name }}", "Rapor Tarihi: {{ generated_at }}"),
            ("Finansal Alanlar: {{ pillars_label }}", "Yayın Tarihi: {{ source_date }}"),
        ]
    )
    for row_idx, (left_txt, right_txt) in enumerate(pairs):
        row = meta_table.rows[row_idx]
        for col_idx, txt in enumerate((left_txt, right_txt)):
            cell = row.cells[col_idx]
            _set_cell_shading(cell, "F3F6FA")
            p = cell.paragraphs[0]
            run = p.add_run(txt)
            run.font.size = Pt(9.5)
            run.font.color.rgb = _hex_to_rgb(secondary_color) if row_idx == 0 else RGBColor(0x37, 0x41, 0x51)

    url_p = doc.add_paragraph()
    url_p.paragraph_format.space_before = Pt(4)
    url_run = url_p.add_run(
        "Source Link: {{ source_url }}" if is_en else "Kaynak Bağlantısı: {{ source_url }}"
    )
    url_run.font.size = Pt(8.5)
    url_run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

    # Section 1
    h1 = doc.add_paragraph()
    h1.paragraph_format.space_before = Pt(10)
    h1.paragraph_format.space_after = Pt(4)
    h1_r = h1.add_run("1. Executive Summary" if is_en else "1. Yönetici Özeti")
    h1_r.bold = True
    h1_r.font.size = Pt(13)
    h1_r.font.color.rgb = _hex_to_rgb(secondary_color)

    exec_p = doc.add_paragraph("{{ executive_summary }}")
    exec_p.paragraph_format.space_after = Pt(8)

    # Section 2
    h2 = doc.add_paragraph()
    h2.paragraph_format.space_before = Pt(8)
    h2.paragraph_format.space_after = Pt(4)
    h2_r = h2.add_run(
        "2. Key Numerical Data & Indicators" if is_en else "2. Öne Çıkan Sayısal Veriler ve Göstergeler"
    )
    h2_r.bold = True
    h2_r.font.size = Pt(13)
    h2_r.font.color.rgb = _hex_to_rgb(secondary_color)

    metrics_p = doc.add_paragraph(
        "{% for m in key_metrics %}• {{ m.label }}: {{ m.value }}{% if m.context %} ({{ m.context }}){% endif %}\n{% endfor %}"
    )
    metrics_p.paragraph_format.space_after = Pt(6)

    # Section 3
    h3 = doc.add_paragraph()
    h3.paragraph_format.space_before = Pt(8)
    h3.paragraph_format.space_after = Pt(4)
    h3_r = h3.add_run(
        "3. Thematic Analysis & Corporate Assessment" if is_en else "3. Tematik Analiz ve Kurumsal Değerlendirme"
    )
    h3_r.bold = True
    h3_r.font.size = Pt(13)
    h3_r.font.color.rgb = _hex_to_rgb(secondary_color)

    sec_p = doc.add_paragraph(
        "{% for sec in sections %}{{ sec.heading }}\n{{ sec.body }}\n\n{% endfor %}"
    )
    sec_p.paragraph_format.space_after = Pt(6)

    # Section 4
    h4 = doc.add_paragraph()
    h4.paragraph_format.space_before = Pt(8)
    h4.paragraph_format.space_after = Pt(4)
    h4_r = h4.add_run(
        "4. Market Impact & Strategic Takeaways" if is_en else "4. Piyasa Etkisi ve Stratejik Çıkarımlar"
    )
    h4_r.bold = True
    h4_r.font.size = Pt(13)
    h4_r.font.color.rgb = _hex_to_rgb(secondary_color)

    imp_p = doc.add_paragraph("{{ market_impact_tr }}")
    imp_p.paragraph_format.space_after = Pt(4)

    take_p = doc.add_paragraph("{{ strategic_takeaways_tr }}")
    take_p.paragraph_format.space_after = Pt(8)

    # Footer / Grounding note
    foot = doc.add_paragraph()
    foot.alignment = WD_ALIGN_PARAGRAPH.LEFT
    foot_r = foot.add_run(
        "Verification & Corporate Voice Note: {{ grounding_note }}"
        if is_en
        else "Doğrulama ve Kurumsal Dil Notu: {{ grounding_note }}"
    )
    foot_r.italic = True
    foot_r.font.size = Pt(8.5)
    foot_r.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

    doc.save(str(dest_path))
    return dest_path


def _sanitize_filename(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    cleaned = re.sub(r"[^A-Za-z0-9\-_]+", "_", text.translate(tr_map)).strip("_")
    return cleaned[:70] or "Kurumsal_Rapor"


_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_INLINE_MD_RE = re.compile(r"(\*\*\*[^*\n]+?\*\*\*|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*)")


def _sanitize_xml_value(val: Any) -> Any:
    if isinstance(val, str):
        cleaned = val.replace("\x0c", " ").replace("\x0b", " ")
        return _XML_ILLEGAL_CTRL_RE.sub("", cleaned)
    if isinstance(val, list):
        return [_sanitize_xml_value(item) for item in val]
    if isinstance(val, dict):
        return {k: _sanitize_xml_value(v) for k, v in val.items()}
    return val


def _format_doc_date(raw_date: str, date_style: str) -> str:
    now = datetime.now()
    if raw_date:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw_date.strip())
        if m:
            y, mo, d = m.group(1), m.group(2), m.group(3)
            return f"{d}.{mo}.{y}" if date_style == "dd.mm.yyyy" else f"{y}-{mo}-{d}"
    return now.strftime("%d.%m.%Y") if date_style == "dd.mm.yyyy" else now.strftime("%Y-%m-%d")


def _add_formatted_runs(
    paragraph: Any,
    text: str,
    *,
    font_name: str,
    font_size: float,
    color_rgb: RGBColor = RGBColor(0x00, 0x00, 0x00),
) -> None:
    """Parse inline ***bold-italic***, **bold**, and *italic* spans into styled Word runs."""
    parts = _INLINE_MD_RE.split(text)
    for part in parts:
        if not part:
            continue
        bold = False
        italic = False
        content = part
        if part.startswith("***") and part.endswith("***") and len(part) > 6:
            bold = True
            italic = True
            content = part[3:-3]
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            bold = True
            content = part[2:-2]
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            italic = True
            content = part[1:-1]
        run = paragraph.add_run(content)
        run.bold = bold
        run.italic = italic
        run.font.name = font_name
        run.font.size = Pt(font_size)
        run.font.color.rgb = color_rgb


def _add_body_paragraphs(
    doc: Document,
    text: str,
    *,
    font_name: str,
    font_size: float,
    alignment: int = WD_ALIGN_PARAGRAPH.JUSTIFY,
    color_rgb: RGBColor = RGBColor(0x00, 0x00, 0x00),
) -> None:
    for block in re.split(r"\n{1,}", text.strip()):
        cleaned = block.strip()
        if not cleaned:
            continue
        p = doc.add_paragraph()
        p.alignment = alignment
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.line_spacing = 1.15
        _add_formatted_runs(p, cleaned, font_name=font_name, font_size=font_size, color_rgb=color_rgb)


def _resolve_active_mirror_variant(brief: dict[str, Any], layout: dict[str, Any]) -> dict[str, Any]:
    """Resolve the exact variant styling rules for `_render_mirror_docx`."""
    req_v = str(brief.get("format_variant") or "").strip()
    variants = [v for v in (layout.get("variants") or []) if isinstance(v, dict)]
    matched = next((v for v in variants if v.get("variant_id") == req_v), None)

    if req_v == "titled_essay":
        return {
            "variant_id": "titled_essay",
            "masthead": "",
            "uses_konu_line": False,
            "title_alignment": str((matched or {}).get("title_alignment") or "center"),
            "body_alignment": str((matched or {}).get("body_alignment") or layout.get("body_alignment") or "justify"),
        }
    if req_v == "memo_konu":
        return {
            "variant_id": "memo_konu",
            "masthead": str(brief.get("masthead") or (matched or {}).get("masthead") or layout.get("masthead") or "").strip(),
            "uses_konu_line": True,
            "title_alignment": str((matched or {}).get("title_alignment") or "left"),
            "body_alignment": str((matched or {}).get("body_alignment") or layout.get("body_alignment") or "justify"),
        }
    if matched is not None:
        return {
            "variant_id": str(matched.get("variant_id") or "memo_konu"),
            "masthead": str(brief.get("masthead") or matched.get("masthead") or "").strip()
            if matched.get("variant_id") != "titled_essay"
            else "",
            "uses_konu_line": bool(matched.get("uses_konu_line", False)),
            "title_alignment": str(matched.get("title_alignment") or "left"),
            "body_alignment": str(matched.get("body_alignment") or layout.get("body_alignment") or "justify"),
        }

    uses_konu = bool(layout.get("uses_konu_line", False))
    return {
        "variant_id": "memo_konu" if uses_konu else "titled_essay",
        "masthead": str(brief.get("masthead") or layout.get("masthead") or "").strip() if uses_konu else "",
        "uses_konu_line": uses_konu,
        "title_alignment": "left" if uses_konu else "center",
        "body_alignment": str(layout.get("body_alignment") or "justify"),
    }


def _render_mirror_docx(
    *,
    out_path: Path,
    profile: CompanyProfile,
    brief: dict[str, Any],
    voice_dna: dict[str, Any],
    source_name: str,
    source_url: str,
    source_date: str,
    report_date: str,
    logo_path: Path | None,
    chart_png_path: Path | None = None,
) -> Path:
    """Render a natural, human-authored Word document mirroring the company's uploaded document layout."""
    layout = voice_dna.get("layout_dna") or {}
    active_v = _resolve_active_mirror_variant(brief, layout)
    font_name = str(layout.get("font_name") or "Calibri")
    font_size = float(layout.get("font_size_pt") or 11.0)
    date_style = str(layout.get("date_style") or "dd.mm.yyyy")
    uses_konu = bool(active_v["uses_konu_line"])
    uses_numbered = bool(layout.get("uses_numbered_headings", False))
    uses_bullets = bool(layout.get("uses_bullet_lists", False))
    masthead = str(active_v["masthead"] or "").strip()
    body_align = WD_ALIGN_PARAGRAPH.LEFT if active_v["body_alignment"] == "left" else WD_ALIGN_PARAGRAPH.JUSTIFY
    title_align = WD_ALIGN_PARAGRAPH.CENTER if active_v["title_alignment"] == "center" else WD_ALIGN_PARAGRAPH.LEFT

    pure_black = RGBColor(0x00, 0x00, 0x00)
    body_color = _hex_to_rgb(str(layout.get("body_color") or "#000000"))
    heading_color = _hex_to_rgb(str(layout.get("heading_color") or "#000000"))

    margins = layout.get("margins_in") or {}
    page_w_in = float(layout.get("page_width_in") or 8.27)
    page_h_in = float(layout.get("page_height_in") or 11.69)

    doc = Document()
    date_str = _format_doc_date(report_date or source_date, date_style)

    for section in doc.sections:
        section.page_width = Inches(page_w_in)
        section.page_height = Inches(page_h_in)
        section.top_margin = Inches(float(margins.get("top", 0.95)))
        section.bottom_margin = Inches(float(margins.get("bottom", 0.85)))
        section.left_margin = Inches(float(margins.get("left", 0.79)))
        section.right_margin = Inches(float(margins.get("right", 0.79)))
        section.header_distance = Inches(float(margins.get("header", 0.47)))
        section.footer_distance = Inches(float(margins.get("footer", 0.49)))

        # Borderless 2-column running header: optional logo on left, pure black masthead + date on right
        usable_width = section.page_width - section.left_margin - section.right_margin
        usable_w_in = float(usable_width) / 914400.0
        hdr = section.header
        hdr_tbl = hdr.add_table(rows=1, cols=2, width=usable_width)
        hdr_tbl.autofit = False
        _set_borderless_table(hdr_tbl)
        hdr_tbl.columns[0].width = int(usable_width * 0.56)
        hdr_tbl.columns[1].width = int(usable_width * 0.44)
        # Remove the default leading empty paragraph so header table sits at exact header_distance
        if hdr.paragraphs:
            p0_el = hdr.paragraphs[0]._element
            p0_el.getparent().remove(p0_el)

        left_cell = hdr_tbl.cell(0, 0)
        left_p = left_cell.paragraphs[0]
        left_p.paragraph_format.space_before = Pt(0)
        left_p.paragraph_format.space_after = Pt(0)
        if logo_path is not None and logo_path.exists():
            try:
                with Image.open(logo_path) as im:
                    lw, lh = im.size
                target_h = 0.58
                calc_w = target_h * (lw / max(1, lh))
                max_w = usable_w_in * 0.52
                if calc_w > max_w:
                    left_p.add_run().add_picture(str(logo_path), width=Inches(max_w))
                else:
                    left_p.add_run().add_picture(str(logo_path), height=Inches(target_h))
            except Exception:
                try:
                    left_p.add_run().add_picture(str(logo_path), height=Inches(0.58))
                except Exception:
                    pass

        right_cell = hdr_tbl.cell(0, 1)
        rp0 = right_cell.paragraphs[0]
        rp0.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        rp0.paragraph_format.space_before = Pt(0)
        if masthead:
            rp0.paragraph_format.space_after = Pt(1)
            mr = rp0.add_run(masthead)
            mr.bold = True
            mr.font.name = font_name
            mr.font.size = Pt(max(8.5, font_size - 2.0))
            mr.font.color.rgb = pure_black

            rp1 = right_cell.add_paragraph()
            rp1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            rp1.paragraph_format.space_before = Pt(0)
            rp1.paragraph_format.space_after = Pt(0)
            dr = rp1.add_run(date_str)
            dr.font.name = font_name
            dr.font.size = Pt(font_size)
            dr.font.color.rgb = pure_black
        else:
            rp0.paragraph_format.space_after = Pt(0)
            dr = rp0.add_run(date_str)
            dr.font.name = font_name
            dr.font.size = Pt(font_size)
            dr.font.color.rgb = pure_black

        # Centered bold PAGE / NUMPAGES XML fields in running footer ("1 / 2" look)
        fp = section.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fp.paragraph_format.space_before = Pt(0)
        fp.paragraph_format.space_after = Pt(0)
        _append_xml_field(fp, "PAGE", font_name=font_name, font_size=font_size, bold=True, color_rgb=pure_black)
        sep_r = fp.add_run(" / ")
        sep_r.bold = True
        sep_r.font.name = font_name
        sep_r.font.size = Pt(font_size)
        sep_r.font.color.rgb = pure_black
        _append_xml_field(fp, "NUMPAGES", font_name=font_name, font_size=font_size, bold=True, color_rgb=pure_black)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = font_name
    normal_style.font.size = Pt(font_size)
    normal_style.font.color.rgb = body_color

    # Render title or Konu: line cleanly without report_title shadowing
    if uses_konu:
        raw_subj = str(brief.get("subject_line") or brief.get("report_title") or "").strip()
        clean_subj = re.sub(r"^(?:(?:Konu|Subject)\s*:\s*)+", "", raw_subj, flags=re.IGNORECASE).strip()
        prefix = "Subject:" if profile.language == "en" else "Konu:"
        title_str = f"{prefix} {clean_subj}" if clean_subj else ""
    else:
        raw_title = str(brief.get("report_title") or brief.get("subject_line") or "").strip()
        title_str = re.sub(r"^(?:(?:Konu|Subject)\s*:\s*)+", "", raw_title, flags=re.IGNORECASE).strip()

    if title_str:
        tp = doc.add_paragraph()
        tp.alignment = title_align
        tp.paragraph_format.space_before = Pt(2 if uses_konu else 12)
        tp.paragraph_format.space_after = Pt(10 if uses_konu else 12)
        tr = tp.add_run(title_str)
        tr.bold = True
        tr.font.name = font_name
        tr.font.size = Pt(font_size)
        tr.font.color.rgb = heading_color

    exec_sum = str(brief.get("executive_summary") or "").strip()
    if exec_sum:
        _add_body_paragraphs(
            doc,
            exec_sum,
            font_name=font_name,
            font_size=font_size,
            alignment=body_align,
            color_rgb=body_color,
        )

    sec_list = [s for s in (brief.get("sections") or []) if isinstance(s, dict)]
    chart_inserted = False
    usable_chart_w_in = max(4.8, float(page_w_in) - float(margins.get("left", 0.79)) - float(margins.get("right", 0.79)))

    def _insert_chart_image() -> None:
        nonlocal chart_inserted
        if chart_inserted or chart_png_path is None or not chart_png_path.exists():
            return
        try:
            cp = doc.add_paragraph()
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cp.paragraph_format.space_before = Pt(6)
            cp.paragraph_format.space_after = Pt(8)
            cp.add_run().add_picture(str(chart_png_path), width=Inches(min(6.6, usable_chart_w_in)))
            chart_inserted = True
        except Exception:
            pass

    if len(sec_list) <= 1 and chart_png_path is not None:
        # Check if single section has multiple paragraphs; insert chart after first paragraph if so, else after exec_sum
        if not sec_list or "\n\n" not in str(sec_list[0].get("body") or ""):
            _insert_chart_image()

    for sec_idx, sec in enumerate(sec_list):
        heading = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "").strip()
        if heading:
            if not uses_numbered:
                heading = re.sub(r"^\d+[\.\)]\s+", "", heading)
            if heading.lower() not in {masthead.lower(), title_str.lower()}:
                hp = doc.add_paragraph()
                hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
                hp.paragraph_format.space_before = Pt(8)
                hp.paragraph_format.space_after = Pt(4)
                hr = hp.add_run(heading)
                hr.bold = True
                hr.font.name = font_name
                hr.font.size = Pt(font_size)
                hr.font.color.rgb = heading_color
        if body:
            if not chart_inserted and len(sec_list) == 1 and "\n\n" in body and chart_png_path is not None:
                body_parts = [b.strip() for b in re.split(r"\n{2,}", body) if b.strip()]
                mid_idx = max(1, len(body_parts) // 2)
                _add_body_paragraphs(
                    doc,
                    "\n\n".join(body_parts[:mid_idx]),
                    font_name=font_name,
                    font_size=font_size,
                    alignment=body_align,
                    color_rgb=body_color,
                )
                _insert_chart_image()
                _add_body_paragraphs(
                    doc,
                    "\n\n".join(body_parts[mid_idx:]),
                    font_name=font_name,
                    font_size=font_size,
                    alignment=body_align,
                    color_rgb=body_color,
                )
            else:
                _add_body_paragraphs(
                    doc,
                    body,
                    font_name=font_name,
                    font_size=font_size,
                    alignment=body_align,
                    color_rgb=body_color,
                )
        if not chart_inserted and len(sec_list) >= 2 and sec_idx == 0:
            _insert_chart_image()

    if not chart_inserted:
        _insert_chart_image()

    if uses_bullets and (brief.get("key_metrics") or []):
        for m in brief.get("key_metrics") or []:
            if not isinstance(m, dict):
                continue
            bp = doc.add_paragraph()
            bp.paragraph_format.space_after = Pt(3)
            ctx = f" ({m['context']})" if m.get("context") else ""
            br = bp.add_run(f"• {m.get('label', '')}: {m.get('value', '')}{ctx}")
            br.font.name = font_name
            br.font.size = Pt(font_size)
            br.font.color.rgb = body_color

    for tail_key in ("market_impact_tr", "strategic_takeaways_tr"):
        tail_txt = str(brief.get(tail_key) or "").strip()
        if tail_txt:
            _add_body_paragraphs(
                doc,
                tail_txt,
                font_name=font_name,
                font_size=font_size,
                alignment=body_align,
                color_rgb=body_color,
            )

    # Discreet source attribution at the end of the document (never in running footer)
    if source_name or source_url:
        attr_label = "Source" if profile.language == "en" else "Kaynak"
        attr_parts = [p for p in (source_name, source_url) if p]
        sp = doc.add_paragraph()
        sp.alignment = WD_ALIGN_PARAGRAPH.LEFT
        sp.paragraph_format.space_before = Pt(12)
        sp.paragraph_format.space_after = Pt(0)
        sr = sp.add_run(f"{attr_label}: {' — '.join(attr_parts)}")
        sr.italic = True
        sr.font.name = font_name
        sr.font.size = Pt(8.5)
        sr.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

    doc.save(str(out_path))
    return out_path


class WordRenderer:
    """Renders structured FinancialBrief dicts into branded .docx files inside WORKSPACE_ROOT."""

    def __init__(self, guard: WorkspaceGuard, profile_manager: ProfileManager) -> None:
        self.guard = guard
        self.profile_manager = profile_manager

    def ensure_bundled_template(self) -> Path:
        tpl_path = _bundled_template_path()
        if not tpl_path.exists():
            build_default_template_docx(tpl_path)
        return tpl_path

    def render(
        self,
        *,
        profile: CompanyProfile,
        brief: dict[str, Any],
        source_name: str,
        source_url: str,
        source_date: str = "",
        report_date: str = "",
        pillars_label: str = "",
        grounding_note: str = "",
        voice_dna: dict[str, Any] | None = None,
    ) -> Path:
        custom_tpl = self.profile_manager.get_custom_template_path(profile.company_id)
        is_en = profile.language == "en"
        now_local = datetime.now()
        now_str = (
            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if is_en
            else now_local.strftime("%d.%m.%Y %H:%M")
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        default_title = "Corporate Financial Brief" if is_en else "Finansal Kurumsal Özet Raporu"
        title_str = str(brief.get("report_title") or default_title)
        safe_slug = _sanitize_filename(title_str)

        out_rel = f"profiles/{profile.company_id}/output/{stamp}_{safe_slug}.docx"
        out_path = self.guard.resolve_inside(out_rel)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        logo_path = self.profile_manager.get_logo_path(profile.company_id)

        sanitized_brief = _sanitize_xml_value(brief)
        layout_dna = (voice_dna or {}).get("layout_dna") or {}
        has_company_docs = int((voice_dna or {}).get("document_count") or 0) > 0
        colors_cfg = layout_dna.get("colors") or {}
        chart_palette = colors_cfg.get("chart_palette") or [
            profile.brand_color,
            profile.secondary_color,
            "#156082",
            "#3B7D23",
        ]
        frame_color = str(colors_cfg.get("table_frame") or profile.secondary_color or "#CBD5E1")
        chart_png_bytes = _render_charts_panel_png(
            sanitized_brief.get("charts") or [],
            chart_palette=chart_palette,
            frame_color=frame_color,
            text_color=str(colors_cfg.get("text") or "#000000"),
            muted_color=str(colors_cfg.get("muted") or "#595959"),
        )
        chart_tmp_rel = f".cache/chart_{uuid.uuid4().hex}.png"
        chart_tmp_path: Path | None = None
        if chart_png_bytes:
            chart_tmp_path = self.guard.write_bytes(chart_tmp_rel, chart_png_bytes, max_bytes=15 * 1024 * 1024)

        try:
            # When company uploaded sample documents and no custom docxtpl template was provided,
            # mirror the company's actual human-authored document format cleanly.
            if custom_tpl is None and has_company_docs and not layout_dna.get("has_metadata_table", False):
                _render_mirror_docx(
                    out_path=out_path,
                    profile=profile,
                    brief=sanitized_brief,
                    voice_dna=voice_dna or {},
                    source_name=str(_sanitize_xml_value(source_name)),
                    source_url=str(_sanitize_xml_value(source_url)),
                    source_date=str(_sanitize_xml_value(source_date)),
                    report_date=str(_sanitize_xml_value(report_date)),
                    logo_path=logo_path,
                    chart_png_path=chart_tmp_path,
                )
                self.guard.audit("DOCX_RENDER", f"Generated mirrored report {self.guard.relative_path(out_path)}")
                return out_path

            if custom_tpl is not None and custom_tpl.exists():
                tpl_to_use = custom_tpl
            else:
                brand_tpl = self.guard.resolve_inside(f"profiles/{profile.company_id}/templates/.generated_brand_tpl.docx")
                build_default_template_docx(
                    brand_tpl,
                    brand_color=profile.brand_color,
                    secondary_color=profile.secondary_color,
                    language=profile.language,
                )
                tpl_to_use = brand_tpl

            default_pillar = "General Finance" if is_en else "Genel Finans"
            default_grounding = (
                "All numerical data verified against the source document."
                if is_en
                else "Tüm sayısal veriler kaynak dokümanla doğrulanmıştır."
            )
            localized_source_date = (
                source_date or now_str
                if is_en
                else (_format_doc_date(source_date, "dd.mm.yyyy") if source_date else now_str)
            )
            context = {
                "company_name": profile.display_name,
                "company_sector": profile.sector,
                "report_title": title_str,
                "source_name": source_name,
                "source_url": source_url,
                "source_date": localized_source_date,
                "generated_at": now_str,
                "pillars_label": pillars_label or ", ".join(brief.get("pillars", [default_pillar])),
                "executive_summary": brief.get("executive_summary", ""),
                "key_metrics": brief.get("key_metrics", []),
                "sections": brief.get("sections", []),
                "market_impact_tr": brief.get("market_impact_tr", ""),
                "strategic_takeaways_tr": brief.get("strategic_takeaways_tr", ""),
                "grounding_note": grounding_note or default_grounding,
            }

            tpl = DocxTemplate(str(tpl_to_use))
            jinja_env = Environment(autoescape=True)
            tpl.render(_sanitize_xml_value(context), jinja_env=jinja_env)
            tpl.save(str(out_path))

            if (logo_path is not None and logo_path.exists()) or (chart_tmp_path is not None and chart_tmp_path.exists()):
                try:
                    doc = Document(str(out_path))
                    modified = False
                    if chart_tmp_path is not None and chart_tmp_path.exists() and doc.paragraphs:
                        target_p = next(
                            (p for p in doc.paragraphs if "4." in p.text and ("Market Impact" in p.text or "Piyasa Etkisi" in p.text)),
                            doc.paragraphs[-1],
                        )
                        cp = target_p.insert_paragraph_before()
                        cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        cp.add_run().add_picture(str(chart_tmp_path), width=Inches(6.2))
                        modified = True
                    if logo_path is not None and logo_path.exists() and doc.paragraphs:
                        first_p = doc.paragraphs[0]
                        run = first_p.insert_paragraph_before().add_run()
                        run.add_picture(str(logo_path), width=Inches(1.3))
                        modified = True
                    if modified:
                        doc.save(str(out_path))
                except Exception:
                    pass

            self.guard.audit("DOCX_RENDER", f"Generated report {self.guard.relative_path(out_path)}")
            return out_path
        finally:
            if chart_tmp_path is not None:
                self.guard.remove_file(chart_tmp_rel)
