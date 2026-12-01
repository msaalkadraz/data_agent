"""Synthesizes source reports into company-taught Turkish Word briefs using BYOK LLM or Offline fallback."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from macro_agent.connectors.db import StateDB
from macro_agent.extractors.parser import fetch_and_extract_url
from macro_agent.llm.oauth import OAuthFlowManager
from macro_agent.llm.providers import LLMClient, LLMConfig
from macro_agent.llm.secrets import SecretStore
from macro_agent.profiles.manager import ProfileManager
from macro_agent.profiles.schema import CompanyProfile
from macro_agent.renderer.builder import WordRenderer
from macro_agent.security.sandbox import WorkspaceGuard

from .classifier import PILLAR_LABELS
from .schemas import BriefSection, FinancialBrief, verify_numerical_grounding
from .trainer import CompanyTrainer
from .voice_analyzer import filter_prose_lines, load_voice_dna


def _extract_candidate_numbers(text: str, limit: int = 5) -> list[dict[str, str]]:
    metrics: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in re.finditer(r"([A-Za-zÇĞİÖŞÜçğıöşü\s]{3,40}?)\s*[:\-]?\s*(%?\s*[-+]?\d+(?:[.,]\d+)?\s*%?)", text):
        label = re.sub(r"\s+", " ", match.group(1)).strip(" -:")
        val = match.group(2).strip()
        if not any(ch.isdigit() for ch in val):
            continue
        if len(val) < 2 or val in {"2024", "2025", "2026"}:
            continue
        if "%" not in val and "." not in val and "," not in val:
            continue
        key = f"{label}:{val}"
        if key in seen or len(label) < 4:
            continue
        seen.add(key)
        metrics.append({"label": label[:45], "value": val, "context": "Kaynak metin"})
        if len(metrics) >= limit:
            break
    return metrics


def _select_prompt_glossary_lines(
    glossary: dict[str, dict[str, str]],
    query_text: str,
    *,
    max_lines: int = 65,
) -> list[str]:
    """Always include all custom_company_terms first, then context-matched and balanced pillar terms."""
    lines: list[str] = []
    seen: set[str] = set()
    lower_q = query_text.lower()

    def _add(k: str, v: str, pillar: str = "") -> None:
        entry = f"- {k} => {v}" + (f" [{pillar}]" if pillar else "")
        key = k.strip().lower()
        if key not in seen:
            seen.add(key)
            lines.append(entry)

    # 1) Always include all company-specific custom terms
    custom_bucket = glossary.get("custom_company_terms")
    if isinstance(custom_bucket, dict):
        for k, v in custom_bucket.items():
            _add(str(k), str(v), "custom")

    # 2) Include terms from any pillar that appear in the source text/title
    for p_key, bucket in glossary.items():
        if p_key == "custom_company_terms" or not isinstance(bucket, dict):
            continue
        for k, v in bucket.items():
            if len(lines) >= max_lines:
                return lines
            if str(k).lower() in lower_q or str(v).lower() in lower_q:
                _add(str(k), str(v), p_key)

    # 3) Round-robin across all remaining pillars so every pillar is represented
    pillar_iters = [
        (p_key, list(bucket.items()))
        for p_key, bucket in glossary.items()
        if p_key != "custom_company_terms" and isinstance(bucket, dict)
    ]
    idx = 0
    while len(lines) < max_lines and pillar_iters:
        progressed = False
        for p_key, items in pillar_iters:
            if idx < len(items) and len(lines) < max_lines:
                k, v = items[idx]
                _add(str(k), str(v), p_key)
                progressed = True
        if not progressed:
            break
        idx += 1

    return lines


def _select_layout_variant(
    layout_dna: dict[str, Any],
    *,
    item_id: int = 0,
    requested_variant: str = "",
) -> dict[str, Any]:
    """Pick an active layout variant from `layout_dna['variants']` or synthesize one from flat layout_dna."""
    variants = [v for v in (layout_dna.get("variants") or []) if isinstance(v, dict) and v.get("variant_id")]
    req = requested_variant.strip()
    if req:
        for v in variants:
            if v.get("variant_id") == req:
                return v
        if req == "titled_essay":
            return {
                "variant_id": "titled_essay",
                "label": "Başlıklı Makro Görünüm Yazısı",
                "masthead": "",
                "uses_konu_line": False,
                "title_alignment": "center",
                "body_alignment": str(layout_dna.get("body_alignment") or "justify"),
                "subheadings_expected": "0",
                "opening_sample": "",
            }
        if req == "memo_konu":
            return {
                "variant_id": "memo_konu",
                "label": "Kurumsal Not (Masthead + Konu:)",
                "masthead": str(layout_dna.get("masthead") or ""),
                "uses_konu_line": True,
                "title_alignment": "left",
                "body_alignment": str(layout_dna.get("body_alignment") or "justify"),
                "subheadings_expected": "0-1",
                "opening_sample": "",
            }

    if variants:
        if len(variants) > 1 and item_id > 0:
            return variants[(int(item_id) - 1) % len(variants)]
        return variants[0]

    is_structured = (
        layout_dna.get("narrative_mode") == "structured_brief"
        or bool(layout_dna.get("has_metadata_table"))
        or bool(layout_dna.get("uses_bullet_lists"))
    )
    uses_konu = bool(layout_dna.get("uses_konu_line"))
    variant_id = "structured_brief" if is_structured else ("memo_konu" if uses_konu else "titled_essay")
    openings = layout_dna.get("sample_openings") or []
    return {
        "variant_id": variant_id,
        "label": variant_id,
        "masthead": str(layout_dna.get("masthead") or "") if variant_id == "memo_konu" else "",
        "uses_konu_line": uses_konu,
        "title_alignment": "left" if uses_konu or is_structured else "center",
        "body_alignment": str(layout_dna.get("body_alignment") or "justify"),
        "subheadings_expected": "1-2" if is_structured else ("0-1" if uses_konu else "0"),
        "opening_sample": openings[0]["opening"] if openings else "",
    }


def _build_offline_brief(
    *,
    profile: CompanyProfile,
    voice_dna: dict[str, Any],
    source_name: str,
    title: str,
    summary: str,
    extracted_text: str,
    pillars: list[str],
    glossary: dict[str, dict[str, str]],
    active_variant: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministic Turkish/English corporate preview generator requiring no paid LLM key."""
    is_en = profile.language == "en"
    lang = "en" if is_en else "tr"
    pillar_names = [PILLAR_LABELS[p][lang] for p in pillars if p in PILLAR_LABELS] or (
        ["Macroeconomics & Finance"] if is_en else ["Makroekonomi & Finans"]
    )
    phrases = voice_dna.get("recurring_phrases") or []
    default_endings = ["is assessed", "is monitored"] if is_en else ["değerlendirilmektedir", "izlenmiştir"]
    preferred_endings = voice_dna.get("preferred_endings") or default_endings
    ending = preferred_endings[0] if preferred_endings else default_endings[0]

    layout_dna = voice_dna.get("layout_dna") or {}
    is_prose_mode = layout_dna.get("narrative_mode") == "prose_essay"

    all_clean_lines = [ln.strip() for ln in filter_prose_lines(extracted_text) if len(ln.strip()) > 35]
    if not all_clean_lines:
        all_clean_lines = [ln.strip() for ln in extracted_text.splitlines() if len(ln.strip()) > 35]
    clean_lines = all_clean_lines[:6]
    raw_digest = " ".join(clean_lines)[:950] if clean_lines else (summary or title)

    if is_prose_mode:
        variant = active_variant or _select_layout_variant(layout_dna)
        v_id = str(variant.get("variant_id") or "titled_essay")
        masthead = str(variant.get("masthead") or "") if v_id == "memo_konu" else ""
        uses_konu = bool(variant.get("uses_konu_line"))
        sub_expected = str(variant.get("subheadings_expected") or "0")

        excluded_heads = {masthead.lower(), title.lower(), "konu:", "subject:"}
        candidate_heads = [
            h
            for h in (voice_dna.get("typical_headings") or [])
            if h.strip()
            and h.strip().lower() not in excluded_heads
            and not re.search(r"\((?:%|yüzde|baz puan)\)", h, re.IGNORECASE)
        ]
        chosen_subheading = candidate_heads[0] if (v_id == "memo_konu" and sub_expected != "0" and candidate_heads) else ""

        # Build multiple cohesive paragraphs from source text for rich ~2-page offline previews
        prose_chunks: list[str] = []
        buf_lines: list[str] = []
        buf_words = 0
        for ln in all_clean_lines[:140]:
            buf_lines.append(ln)
            buf_words += len(ln.split())
            if buf_words >= 115:
                prose_chunks.append(" ".join(buf_lines))
                buf_lines = []
                buf_words = 0
                if len(prose_chunks) >= 7:
                    break
        if buf_lines and len(prose_chunks) < 7:
            prose_chunks.append(" ".join(buf_lines))

        lead_chunk = prose_chunks[0] if prose_chunks else (summary or title)
        extra_chunks = prose_chunks[1:]

        clean_title = re.sub(r"^(?:(?:Konu|Subject)\s*:\s*)+", "", title.strip(), flags=re.IGNORECASE)
        if is_en:
            subject_line = f"Subject: {clean_title}"[:120] if uses_konu else ""
            exec_sum = (
                f"Recent developments highlighted in {source_name}'s '{clean_title}' release point to evolving "
                f"macroeconomic and market dynamics across {', '.join(pillar_names[:2])}. {lead_chunk}"
            ).strip()
            closing_para = (
                f"Within {profile.display_name}'s {profile.sector} perspective, funding conditions, yield curve dynamics, "
                f"and cross-border liquidity shifts warrant close monitoring alongside the thresholds cited in the source release."
            )
            body_paras = extra_chunks + [closing_para]
            body_para = "\n\n".join(p for p in body_paras if p.strip())
        else:
            subject_line = f"Konu: {clean_title}"[:120] if uses_konu else ""
            exec_sum = (
                f"{source_name} tarafından yayımlanan '{clean_title}' başlıklı değerlendirme, {', '.join(pillar_names[:2])} "
                f"eksenindeki güncel fiyatlama dinamiklerini ortaya koymaktadır. {lead_chunk}"
            ).strip()
            closing_para = (
                f"Küresel finansal koşullardaki değişimlerin fonlama maliyetleri, tahvil getirileri ve risk primleri "
                f"üzerindeki yansımaları {profile.display_name} ({profile.sector}) perspektifinden yakından izlenmeye devam etmektedir. "
                f"Likidite dengesi ve enflasyon beklentilerindeki seyir önümüzdeki dönemde varlık fiyatlamaları açısından belirleyici olabilir."
            )
            body_paras = extra_chunks + [closing_para]
            body_para = "\n\n".join(p for p in body_paras if p.strip())

        brief = FinancialBrief(
            format_variant=v_id,
            masthead=masthead,
            report_title=clean_title[:120],
            subject_line=subject_line,
            pillars=pillar_names,
            executive_summary=exec_sum,
            key_metrics=[],
            sections=[BriefSection(heading=chosen_subheading, body=body_para)],
            charts=[],
            market_impact_tr="",
            strategic_takeaways_tr="",
        )
        return brief.model_dump()

    # Translate/annotate known glossary terms appearing in text (prioritize company custom terms)
    detected_terms: list[str] = []
    lower_src = f"{title} {summary} {extracted_text[:4000]}".lower()
    ordered_buckets: list[dict[str, str]] = []
    if isinstance(glossary.get("custom_company_terms"), dict):
        ordered_buckets.append(glossary["custom_company_terms"])
    for p_key, bucket in glossary.items():
        if p_key != "custom_company_terms" and isinstance(bucket, dict):
            ordered_buckets.append(bucket)
    for bucket in ordered_buckets:
        for en_term, tr_term in bucket.items():
            if en_term.lower() in lower_src and len(detected_terms) < 6:
                detected_terms.append(f"{en_term} -> {tr_term}")

    metrics = _extract_candidate_numbers(f"{summary}\n{extracted_text}")
    if not metrics:
        metrics = [
            {
                "label": "Monitored Scope" if is_en else "İzlenen Kapsam",
                "value": ", ".join(pillar_names[:2]),
                "context": source_name,
            }
        ]

    if is_en:
        phrase_note = f" (with focus on {', '.join(phrases[:3])})" if phrases else ""
        exec_sum = (
            f"The publication '{title}' released by {source_name} {ending} within {profile.display_name}'s "
            f"priority monitoring pillars ({', '.join(pillar_names)}). "
            f"Key findings have been compiled from a corporate risk and treasury management perspective{phrase_note}."
        )
        sections = [
            {
                "heading": voice_dna.get("typical_headings", ["Thematic Analysis"])[0]
                if voice_dna.get("typical_headings")
                else "Source Report Summary & Findings",
                "body": (
                    f"Source Digest: {raw_digest}\n\n"
                    + (f"Matched Corporate Glossary Terms: {', '.join(detected_terms)}." if detected_terms else "")
                ).strip(),
            },
            {
                "heading": "Corporate Financial Risk & Operational Assessment",
                "body": (
                    f"In line with the corporate writing guidelines established for {profile.display_name} ({profile.sector}), "
                    f"implications of these regulatory and macroeconomic developments on funding costs, liquidity planning, "
                    f"and balance sheet sensitivity continue to be closely monitored."
                ),
            },
        ]
        report_title = f"{source_name} Brief: {title}"[:120]
        market_impact = (
            f"Spillovers of global financial conditions through exchange rates, bond yields, and external funding costs "
            f"onto the {profile.sector} sector remain under close review."
        )
        takeaways = (
            f"1) Treasury and risk teams are advised to review the quantitative thresholds cited in the source report.\n"
            f"2) Internal stakeholder briefing notes for {profile.display_name} have been updated per corporate style rules."
        )
    else:
        phrase_note = f" ({', '.join(phrases[:3])} odaklı yaklaşımımızla)" if phrases else ""
        exec_sum = (
            f"{source_name} tarafından yayımlanan '{title}' başlıklı çalışma, {profile.display_name} kurumunun "
            f"öncelikli izleme alanları ({', '.join(pillar_names)}) kapsamında {ending}. "
            f"Kaynak yayında öne çıkan temel bulgular kurumsal risk ve hazine yönetimi perspektifinden derlenmiştir{phrase_note}."
        )
        sections = [
            {
                "heading": voice_dna.get("typical_headings", ["Tematik Analiz"])[0]
                if voice_dna.get("typical_headings")
                else "Kaynak Rapor Özeti ve Bulgular",
                "body": (
                    f"Kaynak Metin Derlemesi: {raw_digest}\n\n"
                    + (f"Kurum Sözlüğü ile Eşleşen Terimler: {', '.join(detected_terms)}." if detected_terms else "")
                ).strip(),
            },
            {
                "heading": "Kurumsal Finansal Risk ve Operasyonel Değerlendirme",
                "body": (
                    f"{profile.display_name} ({profile.sector}) için belirlenen kurumsal yazım rehberi doğrultusunda, "
                    f"ilgili düzenleyici ve makroekonomik gelişmelerin fonlama maliyetleri, likidite planlaması ve "
                    f"bilanço duyarlılığı üzerindeki etkileri yakından {ending}."
                ),
            },
        ]
        report_title = f"{source_name} Değerlendirmesi: {title}"[:120]
        market_impact = (
            f"Küresel finansal koşullardaki değişimlerin kur, tahvil getirileri ve dış finansman maliyetleri "
            f"kanalıyla Türkiye piyasalarına ve {profile.sector} sektörüne yansımaları dikkatle {ending}."
        )
        takeaways = (
            f"1) Hazine ve risk ekiplerince kaynak rapordaki sayısal eşiklerin haftalık komite gündemine alınması "
            f"önerilmektedir.\n"
            f"2) {profile.display_name} kurumsal dil ve sözlük tercihlerine uygun olarak iç paydaş bilgilendirme "
            f"notu güncellenmiştir."
        )

    brief = FinancialBrief(
        format_variant="structured_brief",
        report_title=report_title,
        pillars=pillar_names,
        executive_summary=exec_sum,
        key_metrics=[m for m in metrics],  # type: ignore[arg-type]
        sections=sections,  # type: ignore[arg-type]
        market_impact_tr=market_impact,
        strategic_takeaways_tr=takeaways,
    )
    return brief.model_dump()


class BriefSynthesizer:
    """End-to-end generator: source extraction -> company voice + RAG -> BYOK LLM -> .docx output."""

    def __init__(
        self,
        *,
        guard: WorkspaceGuard,
        db: StateDB,
        profile_manager: ProfileManager,
        trainer: CompanyTrainer,
        secrets: SecretStore,
        renderer: WordRenderer,
    ) -> None:
        self.guard = guard
        self.db = db
        self.profile_manager = profile_manager
        self.trainer = trainer
        self.secrets = secrets
        self.renderer = renderer

    def get_llm_config(self, company_id: str) -> LLMConfig:
        cfg_dict = self.db.get_setting(company_id, "llm_config", {}) or {}
        provider = str(cfg_dict.get("provider") or "offline").lower().strip()
        model = str(cfg_dict.get("model") or "")
        base_url = str(cfg_dict.get("base_url") or "")
        temperature = float(cfg_dict.get("temperature", 0.2))
        if provider in {"openai_oauth", "gemini_oauth"}:
            api_key = OAuthFlowManager(self.secrets, self.db).get_valid_access_token(company_id, provider)
        else:
            api_key = self.secrets.get_secret(company_id, f"llm_api_key_{provider}") or self.secrets.get_secret(
                company_id, "llm_api_key"
            )
        return LLMConfig(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=temperature,
        )

    def generate_for_item(
        self,
        company_id: str,
        item_id: int,
        *,
        preloaded_source_text: str | None = None,
        format_variant: str = "",
    ) -> dict[str, Any]:
        profile = self.profile_manager.get_profile(company_id)
        item = self.db.get_discovered_item(company_id, item_id)
        if not item:
            raise FileNotFoundError(f"Discovered item {item_id} not found for '{company_id}'.")

        source_text = preloaded_source_text or ""
        if not source_text:
            try:
                fetched = fetch_and_extract_url(
                    self.guard,
                    item["url"],
                    pdf_url=item.get("pdf_url") or "",
                )
                source_text = fetched.get("text") or ""
            except Exception as exc:
                source_text = f"{item['title']}\n\n{item.get('summary', '')}\n[Kaynak içerik indirme notu: {exc}]"

        if not source_text.strip():
            source_text = f"{item['title']}\n\n{item.get('summary', '')}"

        is_en = profile.language == "en"
        lang = "en" if is_en else "tr"
        voice_dna = load_voice_dna(self.guard, company_id, language=lang)
        layout_dna = voice_dna.get("layout_dna") or {}
        active_variant = _select_layout_variant(layout_dna, item_id=item_id, requested_variant=format_variant)

        glossary = self.trainer.load_glossary(company_id)
        style_examples = self.trainer.retrieve_style_examples(company_id, f"{item['title']} {source_text[:1000]}", top_k=3)
        learned_edits = self.trainer.load_learned_edits(company_id)[-6:]
        llm_cfg = self.get_llm_config(company_id)

        pillars = item.get("financial_pillars") or ["macro_central_banking"]
        pillar_labels = [PILLAR_LABELS[p][lang] for p in pillars if p in PILLAR_LABELS]

        if llm_cfg.provider == "offline" or (
            llm_cfg.provider in {"gemini", "openai", "anthropic", "gemini_oauth", "openai_oauth"} and not llm_cfg.api_key
        ):
            brief_dict = _build_offline_brief(
                profile=profile,
                voice_dna=voice_dna,
                source_name=item["source_name"],
                title=item["title"],
                summary=item.get("summary") or "",
                extracted_text=source_text,
                pillars=pillars,
                glossary=glossary,
                active_variant=active_variant,
            )
            used_provider = "offline"
            used_model = "deterministic-en-v1" if is_en else "deterministic-tr-v1"
        else:
            glossary_lines = _select_prompt_glossary_lines(
                glossary, f"{item['title']} {item.get('summary', '')} {source_text[:4000]}"
            )
            v_id = str(active_variant.get("variant_id") or "titled_essay")
            uses_konu = bool(active_variant.get("uses_konu_line"))
            masthead_hint = str(active_variant.get("masthead") or "") if v_id == "memo_konu" else ""
            sub_expected = str(active_variant.get("subheadings_expected") or ("0" if v_id == "titled_essay" else "0-1"))
            v_opening = str(active_variant.get("opening_sample") or "")
            if not v_opening and not (layout_dna.get("variants") or []):
                openings_list = layout_dna.get("sample_openings") or []
                if openings_list:
                    v_opening = f"[{openings_list[0]['filename']}]\n{openings_list[0]['opening']}"

            filtered_examples = [
                ex
                for ex in style_examples
                if not (v_id == "titled_essay" and re.match(r"^(?:Konu|Subject)\s*:", ex["text"].strip(), re.IGNORECASE))
            ] or style_examples
            examples_block = "\n---\n".join(
                f"[{ex['source_file']}]\n{ex['text']}" for ex in filtered_examples
            ) or ("No company sample documents uploaded yet." if is_en else "Henüz şirket örnek metni yok.")
            edits_block = "\n".join(
                f"- Old: '{e['before']}' -> Preferred: '{e['after']}'"
                if is_en
                else f"- Eski: '{e['before']}' -> Tercih edilen: '{e['after']}'"
                for e in learned_edits
            ) or ("None." if is_en else "Yok.")

            is_prose = layout_dna.get("narrative_mode") == "prose_essay"
            learned_pages = int(layout_dna.get("target_pages") or 1)
            learned_words = int(layout_dna.get("target_word_count") or 0)
            if learned_pages >= 2 or learned_words >= 500:
                target_min_words = max(850, min(1250, learned_words if learned_words >= 850 else 950))
                target_max_words = max(1250, int(target_min_words * 1.35))
                target_paras = "5–8"
                target_pages_hint = max(2, learned_pages)
            else:
                target_min_words = 750
                target_max_words = 1150
                target_paras = "5–7"
                target_pages_hint = 2

            schema_example = (
                f'{{"format_variant": {json.dumps(v_id, ensure_ascii=False)}, '
                f'"masthead": {json.dumps(masthead_hint, ensure_ascii=False)}, '
                '"report_title": "...", "subject_line": "...", "pillars": ["..."], '
                '"executive_summary": "...", "key_metrics": [], '
                '"sections": [{"heading": "...", "body": "..."}], '
                '"charts": [{"title": "...", "unit": "%", "chart_type": "bar", "labels": ["..."], '
                '"series": [{"name": "...", "values": [1.0, 2.0, 3.0]}]}], '
                '"market_impact_tr": "", "strategic_takeaways_tr": ""}'
            )

            if is_en:
                if is_prose:
                    sub_rule = (
                        "Include 0 prose subheadings (put `heading: \"\"` in `sections` and split naturally across paragraphs with `\\n\\n`)."
                        if sub_expected == "0"
                        else f"Include {sub_expected} concise natural topic subheading(s) in `sections` (no numbered template headers)."
                    )
                    format_rules = (
                        "FORMAT RULE (AUTHENTIC HUMAN MACRO PROSE): Write continuous, cohesive analytical prose matching a senior "
                        "human economist—NO bullet lists, NO numbered template boxes, and keep `key_metrics: []`. "
                        f"Split paragraphs cleanly with `\\n\\n`. {sub_rule} "
                        "Leave `market_impact_tr` and `strategic_takeaways_tr` blank (`\"\"`) when the main prose already concludes organically."
                    )
                else:
                    format_rules = "Structure clear headings, key metrics, and analytical sections matching the company's uploaded style."

                depth_rule = (
                    f"5) DEPTH & COVERAGE (MULTI-PAGE TARGET: ~{target_pages_hint}+ pages, {target_min_words}–{target_max_words} words across {target_paras} substantive paragraphs of ~120–160 words each): "
                    "Thoroughly unpack EVERYTHING significant reported in the source publication/website without filler repetition: "
                    "(a) headline thesis and core policy/market findings; "
                    "(b) exact causal mechanisms and market transmission channels (yield curves, term premiums, policy rates, balance-sheet/liquidity spillovers, credit spreads, FX/capital flows); "
                    "(c) cross-country, sectoral, or policy comparisons; "
                    "(d) historical benchmarks and quantitative thresholds explicitly cited in the source; and "
                    "(e) macro, financial-stability, and corporate treasury implications.\n"
                    "6) GROUNDED CHARTS RULE: Populate `charts` (up to 2 panels) ONLY when the source text or tables provide >= 3 strictly grounded comparable data points "
                    "(e.g., comparing years, countries, assets, policy rates, or table series). Every numeric value MUST appear verbatim in the source text with the same unit—NEVER convert trillions to billions (e.g. write 1.5 instead of 1500) or back-calculate unstated prior values. "
                    "If insufficient verbatim comparable numbers exist, return `\"charts\": []`."
                )

                opening_rule = (
                    "3) Active format is `memo_konu`: put a crisp analytical subject in `subject_line` starting with 'Subject: ...' "
                    "(natural phrasing, not a forced rhetorical question) and keep `report_title` concise without 'Subject:'.\n"
                    if uses_konu
                    else (
                        "3) Active format is `titled_essay`: leave `subject_line` empty (`\"\"`) and `masthead` empty (`\"\"`); "
                        "put a concise centered-style document title in `report_title` (never start it with 'Subject:').\n"
                    )
                )
                system_prompt = (
                    f"You are the senior financial economist/analyst at {profile.display_name} ({profile.sector}).\n"
                    f"Task: Write a thorough, publication-grade brief about the source publication in natural corporate English matching the exact tone, "
                    f"active layout variant (`{v_id}`), and paragraph rhythm of the company's own documents.\n\n"
                    f"COMPANY VOICE DNA:\n{voice_dna.get('style_rules_prompt')}\n"
                    f"Additional Instructions: {profile.custom_instructions}\n\n"
                    + (f"ACTIVE VARIANT OPENING EXAMPLE:\n{v_opening}\n\n" if v_opening else "")
                    + f"CORPORATE STYLE EXCERPTS:\n{examples_block}\n\n"
                    f"CORPORATE FINANCIAL GLOSSARY:\n" + "\n".join(glossary_lines) + "\n\n"
                    f"LEARNED ANALYST EDITS:\n{edits_block}\n\n"
                    "STRICT RULES:\n"
                    f"1) {format_rules}\n"
                    "2) Use ONLY numbers and facts present in the source text; never fabricate numbers.\n"
                    f"{opening_rule}"
                    f"4) Return ONLY JSON matching this schema:\n{schema_example}\n"
                    f"{depth_rule}"
                )
            else:
                if is_prose:
                    sub_rule = (
                        "Bu varyant (`titled_essay`) ARA BAŞLIK İÇERMEZ (`0` ara başlık): `sections` içindeki `heading` alanını boş (`\"\"`) bırak, "
                        "metni doğal paragraflar (`\\n\\n`) halinde akıt."
                        if sub_expected == "0"
                        else (
                            f"Bu varyantta (`{v_id}`) yalnızca {sub_expected} adet sade, içerikten doğan konu ara başlığı kullanabilirsin; "
                            "asla '1. Yönetici Özeti', 'Kurumsal Finansal Risk...' veya yayın adını başlık olarak yazma."
                        )
                    )
                    format_rules = (
                        "ÖNEMLİ FORMAT KURALI (GERÇEK İNSAN EKONOMİST YAZIMI): Bu şirketin raporları doğrudan kıdemli bir insan "
                        "ekonomistin kaleminden çıkmış akıcı, bütünlüklü paragraflardan oluşur. Yapay numaralı başlıklar veya madde "
                        "listeleri yazma (`key_metrics: []` bırak). Türkçede fiil sonlarını çeşitlendir (-miştir/-mıştır, -mektedir/-maktadır, "
                        "-abilir/-ebilir, -malıdır/-melidir); arka arkaya gelen cümleleri sürekli '-mektedir' ile bitirme ve art arda "
                        "'Sonuç olarak' kalıbını tekrarlama. Paragrafları `\\n\\n` ile ayır. "
                        f"{sub_rule} Ana metin zaten doğal biçimde sonuçlanıyorsa `market_impact_tr` ve `strategic_takeaways_tr` alanlarını boş (`\"\"`) bırak."
                    )
                else:
                    format_rules = "Şirketin yüklediği dokümanlardaki başlık ve madde yapısına uygun net kurumsal rapor üret."

                depth_rule = (
                    f"5) DERİNLİK VE ÇOK SAYFA HEDEFİ (~{target_pages_hint}+ sayfa; her biri ~120–160 kelimelik {target_paras} doyurucu paragrafta toplam {target_min_words}–{target_max_words} kelime): "
                    "Kısa özet geçme! Hedef web sitesinde veya PDF'te yer alan TÜM önemli bulguları, ülke örneklerini ve rakamları gereksiz dolgu cümleleri olmadan ayrıntılı analiz et: "
                    "(a) ana tez ve temel politika/piyasa bulguları; "
                    "(b) nedensel piyasa aktarım mekanizmaları (verim eğrileri, vade primi, politika faizi, bilanço/likidite yayılımları, kredi spreadleri, kur ve sermaye akımları); "
                    "(c) ülke, sektör veya politika karşılaştırmaları; "
                    "(d) kaynakta yer alan tarihsel kıyaslamalar ve sayısal eşikler; "
                    "(e) makroekonomik istikrar ve kurumsal hazine/risk yönetimi çıkarımları.\n"
                    "6) KAYNAĞA DAYALI GRAFİK (`charts`) KURALI: Yalnızca kaynak sitede/PDF'te veya tablolarında birebir geçen >= 3 karşılaştırılabilir sayısal veri noktası "
                    "(ör. yıllar, ülkeler, varlıklar, politika faizleri veya tablo serileri) bulunduğunda en fazla 2 adet `charts` öğesi üret. "
                    "Her grafik değeri kaynak metindeki sayıyla birebir aynı birimde olmalıdır: asla trilyonu milyara çevirme (ör. 1,5 trilyon için 1500 yazma) veya oranlardan ara/eski değer hesaplama (ör. 'iki katına çıkıp 266 milyona ulaştı' ifadesi için 130 tahmin etme). "
                    "Yeterli birebir karşılaştırılabilir veri yoksa `\"charts\": []` döndür."
                )

                if uses_konu:
                    opening_rule = (
                        "3) Aktif format `memo_konu`: `subject_line` alanını `Konu: <doğal, net analitik konu ifadesi>` biçiminde yaz "
                        "(zorlama retorik soru kurma; doğal beyan veya gerekliyse doğal soru olabilir). `report_title` alanına aynı başlığı 'Konu:' olmadan yaz.\n"
                    )
                else:
                    opening_rule = (
                        "3) Aktif format `titled_essay` (Başlıklı Makro Görünüm Yazısı): Bu formatta üst marka (`masthead`) ve `Konu:` satırı YOKTUR. "
                        "`masthead` ve `subject_line` alanlarını mutlaka boş (`\"\"`) bırak; `report_title` alanına sade, insan elinden çıkmış "
                        "kurumsal bir başlık yaz (ör. 'Küresel ... Görünümü Notu', asla 'Konu:' ile başlatma).\n"
                    )

                system_prompt = (
                    f"Sen {profile.display_name} ({profile.sector}) kurumunun kıdemli makroekonomi ve finansal piyasalar analistisin.\n"
                    f"Görevin: Kaynak raporu, aktif düzen varyantına (`{v_id}`) ve şirketin kendi yayınlarındaki cümle ritmine "
                    f"birebir uyan, insan kalemi doğallığında kapsamlı bir Türkçe değerlendirme notuna dönüştürmek.\n\n"
                    f"ŞİRKET SES VE DÜZEN DNA'SI:\n{voice_dna.get('style_rules_prompt')}\n"
                    f"Ek Talimatlar: {profile.custom_instructions}\n\n"
                    + (f"AKTİF VARYANT BAŞLANGIÇ ÖRNEĞİ (YALNIZCA BU FORMATI TAKLİT ET):\n{v_opening}\n\n" if v_opening else "")
                    + f"ŞİRKET METİNLERİNDEN ÖRNEK PARAGRAFLAR:\n{examples_block}\n\n"
                    f"KURUMSAL TERİMLER SÖZLÜĞÜ:\n" + "\n".join(glossary_lines) + "\n\n"
                    f"ANALİST DÜZELTMELERİNDEN ÖĞRENİLENLER:\n{edits_block}\n\n"
                    "KESİN KURALLAR:\n"
                    f"1) {format_rules}\n"
                    "2) Yalnızca kaynak metinde geçen sayıları ve gerçekleri kullan; asla sayı uydurma.\n"
                    f"{opening_rule}"
                    f"4) Yanıtını yalnızca şu JSON şemasında döndür:\n{schema_example}\n"
                    f"{depth_rule}"
                )

            if is_en:
                user_prompt = (
                    f"Source Institution: {item['source_name']}\n"
                    f"Title: {item['title']}\n"
                    f"URL: {item['url']}\n"
                    f"Published Date: {item.get('published_at', '')}\n\n"
                    f"SOURCE TEXT:\n{source_text[:40000]}"
                )
            else:
                user_prompt = (
                    f"Kaynak Kurum: {item['source_name']}\n"
                    f"Başlık: {item['title']}\n"
                    f"URL: {item['url']}\n"
                    f"Yayın Tarihi: {item.get('published_at', '')}\n\n"
                    f"KAYNAK METİN:\n{source_text[:40000]}"
                )
            client = LLMClient(llm_cfg)
            brief_dict = client.generate_json(system_prompt, user_prompt, schema_cls=FinancialBrief)
            # Enforce active variant consistency after LLM response
            brief_dict["format_variant"] = v_id
            if v_id == "titled_essay":
                brief_dict["masthead"] = ""
                brief_dict["subject_line"] = ""
                brief_dict["report_title"] = re.sub(
                    r"^(?:(?:Konu|Subject)\s*:\s*)+", "", str(brief_dict.get("report_title") or ""), flags=re.IGNORECASE
                ).strip() or item["title"]
                if sub_expected == "0":
                    for sec in brief_dict.get("sections") or []:
                        if isinstance(sec, dict):
                            sec["heading"] = ""
            elif v_id == "memo_konu":
                if masthead_hint:
                    brief_dict["masthead"] = masthead_hint
                kept_headings = 0
                max_headings = 1 if sub_expected == "0-1" else (0 if sub_expected == "0" else 2)
                for sec in brief_dict.get("sections") or []:
                    if not isinstance(sec, dict):
                        continue
                    h_txt = str(sec.get("heading") or "").strip()
                    if not h_txt:
                        continue
                    if (
                        h_txt.lower() in {masthead_hint.lower(), str(brief_dict.get("report_title") or "").strip().lower()}
                        or kept_headings >= max_headings
                    ):
                        sec["heading"] = ""
                    else:
                        kept_headings += 1
            used_provider = llm_cfg.provider
            used_model = llm_cfg.resolved_model()

        source_corpus_for_grounding = f"{item['title']}\n{item.get('summary','')}\n{source_text}"
        grounding = verify_numerical_grounding(
            brief_dict,
            source_corpus_for_grounding,
            language=lang,
        )
        # Strip any chart containing ungrounded numbers or fewer than 3 comparable data points
        orig_charts = brief_dict.get("charts") or []
        verified_charts: list[dict[str, Any]] = []
        for ch in grounding.get("valid_charts") or []:
            labels = ch.get("labels") or []
            series_list = ch.get("series") or []
            if (
                len(labels) >= 3
                and series_list
                and all(isinstance(s, dict) and len(s.get("values") or []) >= 3 for s in series_list)
            ):
                verified_charts.append(ch)
        if len(verified_charts) != len(orig_charts):
            brief_dict["charts"] = verified_charts
            grounding = verify_numerical_grounding(
                brief_dict,
                source_corpus_for_grounding,
                language=lang,
            )
        else:
            brief_dict["charts"] = verified_charts
        today_str = datetime.now().strftime("%Y-%m-%d")
        out_path = self.renderer.render(
            profile=profile,
            brief=brief_dict,
            source_name=item["source_name"],
            source_url=item["url"],
            source_date=item.get("published_at") or "",
            report_date=today_str,
            pillars_label=", ".join(pillar_labels),
            grounding_note=grounding["note"],
            voice_dna=voice_dna,
        )
        rel_out = self.guard.relative_path(out_path)
        self.db.update_item_status(company_id, item_id, "generated", doc_path=rel_out)
        report_rec = self.db.add_report_record(
            company_id=company_id,
            item_id=item_id,
            title=str(brief_dict.get("report_title") or item["title"]),
            source_name=item["source_name"],
            source_url=item["url"],
            docx_rel_path=rel_out,
            provider=used_provider,
            model=used_model,
            grounding_ok=grounding["grounding_ok"],
        )
        return {
            "report": report_rec,
            "brief": brief_dict,
            "grounding": grounding,
            "docx_rel_path": rel_out,
        }
