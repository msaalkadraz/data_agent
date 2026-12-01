"""Per-company TF-IDF + RapidFuzz RAG style retriever, glossary manager, and Learn-from-Edit engine."""

from __future__ import annotations

import difflib
import json
import math
import re
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from rapidfuzz import fuzz

from macro_agent.extractors.parser import extract_text_from_local_file
from macro_agent.profiles.manager import ProfileManager
from macro_agent.profiles.schema import CompanyProfile
from macro_agent.security.sandbox import SecurityBoundaryError, WorkspaceGuard

from .voice_analyzer import _extract_primary_logo_bytes, analyze_company_voice, filter_prose_text, load_voice_dna


def _starter_glossary_path() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_yaml = Path(sys._MEIPASS) / "macro_agent" / "brain" / "knowledge" / "starter_financial_glossary.yaml"
        if frozen_yaml.exists():
            return frozen_yaml
    return Path(__file__).resolve().parent / "knowledge" / "starter_financial_glossary.yaml"


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-zçğıöşüA-ZÇĞİÖŞÜ0-9]{2,}", text.lower())


def _chunk_text(text: str, *, chunk_words: int = 120, overlap: int = 25) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    current_words: list[str] = []
    for para in paragraphs:
        words = para.split()
        if len(current_words) + len(words) <= chunk_words:
            current_words.extend(words)
        else:
            if current_words:
                chunks.append(" ".join(current_words))
                current_words = current_words[-overlap:]
            if len(words) > chunk_words:
                for start in range(0, len(words), chunk_words - overlap):
                    piece = " ".join(words[start : start + chunk_words])
                    if len(piece.split()) >= 12:
                        chunks.append(piece)
                current_words = []
            else:
                current_words.extend(words)
    if current_words:
        chunks.append(" ".join(current_words))
    return [c for c in chunks if len(c.split()) >= 8]


class CompanyTrainer:
    """Manages per-company glossary, document TF-IDF RAG index, and edited-DOCX diff learning."""

    def __init__(self, guard: WorkspaceGuard, profile_manager: ProfileManager) -> None:
        self.guard = guard
        self.profile_manager = profile_manager

    def _knowledge_rel(self, company_id: str, filename: str) -> str:
        clean_cid = CompanyProfile.validate_slug(company_id)
        return f"profiles/{clean_cid}/knowledge/{filename}"

    def load_glossary(self, company_id: str) -> dict[str, dict[str, str]]:
        company_id = CompanyProfile.validate_slug(company_id)
        comp_path = self.guard.resolve_inside(self._knowledge_rel(company_id, "glossary.yaml"))
        if not comp_path.exists():
            starter = yaml.safe_load(_starter_glossary_path().read_text(encoding="utf-8")) or {}
            self.guard.write_text(
                comp_path,
                yaml.safe_dump(starter, allow_unicode=True, sort_keys=False),
            )
            return starter
        return yaml.safe_load(comp_path.read_text(encoding="utf-8")) or {}

    def save_glossary(self, company_id: str, glossary: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        comp_rel = self._knowledge_rel(company_id, "glossary.yaml")
        self.guard.write_text(comp_rel, yaml.safe_dump(glossary, allow_unicode=True, sort_keys=False))
        return glossary

    def upsert_glossary_term(self, company_id: str, pillar: str, source_term: str, target_tr: str) -> dict[str, dict[str, str]]:
        glossary = self.load_glossary(company_id)
        pillar_bucket = glossary.setdefault(pillar or "custom_company_terms", {})
        pillar_bucket[source_term.strip()] = target_tr.strip()
        return self.save_glossary(company_id, glossary)

    def train_company_brain(self, company_id: str) -> dict[str, Any]:
        """Rebuild Voice DNA, ensure glossary exists, and build TF-IDF style index from company docs."""
        company_id = CompanyProfile.validate_slug(company_id)
        self.load_glossary(company_id)
        voice_dna = analyze_company_voice(self.guard, self.profile_manager, company_id)

        docs = self.profile_manager.list_training_documents(company_id)
        doc_paths = [self.guard.resolve_inside(str(doc["rel_path"])) for doc in docs]
        extracted_logo = _extract_primary_logo_bytes(doc_paths)
        if extracted_logo:
            self.profile_manager.save_extracted_logo(company_id, extracted_logo)
        else:
            self.guard.remove_file(f"profiles/{company_id}/templates/extracted_logo.png")

        try:
            profile = self.profile_manager.get_profile(company_id)
            colors = (voice_dna.get("layout_dna") or {}).get("colors") or {}
            ext_primary = str(colors.get("primary") or "").upper()
            ext_secondary = str(colors.get("secondary") or "").upper()
            if (
                profile.brand_color.upper() == "#1B365D"
                and profile.secondary_color.upper() == "#2B6CB0"
                and (
                    (ext_primary and ext_primary != "#1B365D")
                    or (ext_secondary and ext_secondary != "#2B6CB0")
                )
            ):
                if ext_primary:
                    profile.brand_color = ext_primary
                if ext_secondary:
                    profile.secondary_color = ext_secondary
                self.profile_manager.save_profile(profile)
        except Exception:
            pass

        chunks_meta: list[dict[str, Any]] = []
        df_counts: Counter[str] = Counter()

        for doc in docs:
            raw_text = extract_text_from_local_file(self.guard, str(doc["rel_path"]), max_chars=120000)
            clean_text = filter_prose_text(raw_text)
            text = clean_text if clean_text.strip() else raw_text
            for chunk in _chunk_text(text):
                tokens = _tokenize(chunk)
                if not tokens:
                    continue
                tf = Counter(tokens)
                for tok in tf:
                    df_counts[tok] += 1
                chunks_meta.append(
                    {
                        "source_file": doc["filename"],
                        "text": chunk,
                        "tf": dict(tf),
                        "len": len(tokens),
                    }
                )

        total_chunks = max(1, len(chunks_meta))
        idf = {tok: round(math.log((total_chunks + 1) / (df + 1)) + 1.0, 4) for tok, df in df_counts.items()}

        index_payload = {
            "company_id": company_id,
            "chunk_count": len(chunks_meta),
            "idf": idf,
            "chunks": chunks_meta,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.guard.write_text(
            self._knowledge_rel(company_id, "tfidf_index.json"),
            json.dumps(index_payload, ensure_ascii=False),
        )
        return {
            "voice_dna": voice_dna,
            "indexed_chunks": len(chunks_meta),
            "document_count": len(docs),
        }

    def retrieve_style_examples(self, company_id: str, query_text: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Return Top-K matching company excerpts via hybrid TF-IDF + RapidFuzz similarity."""
        company_id = CompanyProfile.validate_slug(company_id)
        idx_path = self.guard.resolve_inside(self._knowledge_rel(company_id, "tfidf_index.json"))
        if not idx_path.exists():
            return []

        data = json.loads(idx_path.read_text(encoding="utf-8"))
        chunks = data.get("chunks") or []
        idf = data.get("idf") or {}
        if not chunks:
            return []

        q_tokens = _tokenize(query_text)
        q_tf = Counter(q_tokens)
        q_vec = {tok: (cnt / max(1, len(q_tokens))) * idf.get(tok, 1.0) for tok, cnt in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

        scored: list[tuple[float, dict[str, Any]]] = []
        query_snippet = query_text[:500]
        for ch in chunks:
            ch_tf = ch.get("tf") or {}
            ch_len = max(1, int(ch.get("len", 1)))
            dot = sum(q_vec[tok] * ((ch_tf.get(tok, 0) / ch_len) * idf.get(tok, 1.0)) for tok in q_vec if tok in ch_tf)
            ch_norm = math.sqrt(
                sum(((cnt / ch_len) * idf.get(tok, 1.0)) ** 2 for tok, cnt in ch_tf.items())
            ) or 1.0
            cos_sim = dot / (q_norm * ch_norm)
            fuzzy_sim = fuzz.token_set_ratio(query_snippet, ch["text"][:500]) / 100.0
            score = 0.65 * cos_sim + 0.35 * fuzzy_sim
            scored.append((score, {"source_file": ch["source_file"], "text": ch["text"], "score": round(score, 4)}))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    def load_learned_edits(self, company_id: str) -> list[dict[str, str]]:
        company_id = CompanyProfile.validate_slug(company_id)
        path = self.guard.resolve_inside(self._knowledge_rel(company_id, "learned_edits.json"))
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def learn_from_edited_docx(
        self,
        company_id: str,
        original_docx_rel_path: str,
        edited_docx_bytes: bytes,
    ) -> dict[str, Any]:
        """Compare a previously generated .docx with an analyst-edited .docx and learn terminology/style rules."""
        company_id = CompanyProfile.validate_slug(company_id)
        output_dir = self.guard.resolve_inside(f"profiles/{company_id}/output")
        orig_path = self.guard.resolve_inside(original_docx_rel_path)
        if not orig_path.is_relative_to(output_dir) or orig_path.suffix.lower() != ".docx":
            self.guard.audit(
                "CROSS_COMPANY_ACCESS",
                f"Blocked learn-from-edit outside profiles/{company_id}/output/: {original_docx_rel_path}",
                status="BLOCK",
            )
            raise SecurityBoundaryError(
                f"Original report path must reside strictly inside profiles/{company_id}/output/."
            )
        if not orig_path.exists() or not orig_path.is_file():
            raise FileNotFoundError(f"Original report not found: {original_docx_rel_path}")

        tmp_edit_rel = f".cache/edit_diff_{company_id}_{uuid.uuid4().hex}.docx"
        tmp_edit = self.guard.write_bytes(tmp_edit_rel, edited_docx_bytes, max_bytes=30 * 1024 * 1024)
        try:
            orig_doc = Document(str(orig_path))
            edit_doc = Document(str(tmp_edit))

            orig_paras = [p.text.strip() for p in orig_doc.paragraphs if p.text.strip()]
            edit_paras = [p.text.strip() for p in edit_doc.paragraphs if p.text.strip()]

            matcher = difflib.SequenceMatcher(a=orig_paras, b=edit_paras)
            learned_items = self.load_learned_edits(company_id)
            new_diffs: list[dict[str, str]] = []

            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                if tag == "replace":
                    before = " ".join(orig_paras[i1:i2]).strip()
                    after = " ".join(edit_paras[j1:j2]).strip()
                    if before and after and before != after:
                        entry = {
                            "before": before[:400],
                            "after": after[:400],
                            "learned_at": datetime.now(timezone.utc).isoformat(),
                        }
                        new_diffs.append(entry)

            if new_diffs:
                combined = (learned_items + new_diffs)[-40:]
                self.guard.write_text(
                    self._knowledge_rel(company_id, "learned_edits.json"),
                    json.dumps(combined, indent=2, ensure_ascii=False),
                )
                # Also store edited version in documents/ so Voice DNA & RAG absorb analyst style!
                edit_copy_name = f"duzeltilmis_{orig_path.stem}.docx"
                self.profile_manager.save_training_document(company_id, edit_copy_name, edited_docx_bytes)
                self.train_company_brain(company_id)

            prof_lang = self.profile_manager.get_profile(company_id).language
            return {
                "changes_detected": len(new_diffs),
                "new_diffs": new_diffs,
                "voice_dna": load_voice_dna(self.guard, company_id, language=prof_lang),
            }
        finally:
            self.guard.remove_file(tmp_edit_rel)
