"""Isolated multi-company profile storage jailed inside WORKSPACE_ROOT/profiles/."""

from __future__ import annotations

import json
import uuid
import zipfile
from pathlib import Path
from typing import Iterable

import yaml

from macro_agent.security.sandbox import SecurityBoundaryError, WorkspaceGuard, safe_extract_zip

from .schema import CompanyProfile, slugify_company_name

PROFILE_SUBDIRS = ("documents", "knowledge", "templates", "output")
ALLOWED_DOC_EXTENSIONS = {".docx", ".pdf", ".txt", ".md"}
ALLOWED_TEMPLATE_EXTENSIONS = {".docx"}
ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg"}
ALLOWED_KNOWLEDGE_EXTENSIONS = {".json", ".yaml", ".yml"}


class ProfileManager:
    """Creates, switches, clones, exports, and isolates company profiles inside WORKSPACE_ROOT."""

    ACTIVE_PROFILE_FILE = "data/active_profile.txt"

    def __init__(self, guard: WorkspaceGuard) -> None:
        self.guard = guard
        self.guard.ensure_dir("profiles")
        self.guard.ensure_dir("data")

    def _profile_rel(self, company_id: str, subpath: str = "") -> Path:
        clean = CompanyProfile.validate_slug(company_id)
        base = Path("profiles") / clean
        return base / subpath if subpath else base

    def ensure_default_profile(self) -> CompanyProfile:
        profiles = self.list_profiles(include_archived=False)
        if profiles:
            active_id = self.get_active_company_id()
            for prof in profiles:
                if prof.company_id == active_id:
                    return prof
            self.set_active_company_id(profiles[0].company_id)
            return profiles[0]

        default = self.create_profile(
            display_name="Varsayılan Şirket",
            company_id="varsayilan-sirket",
            sector="Kurumsal Finans & Strateji",
        )
        self.set_active_company_id(default.company_id)
        return default

    def create_profile(
        self,
        display_name: str,
        company_id: str | None = None,
        *,
        sector: str = "Finans & Kurumsal Strateji",
        brand_color: str = "#1B365D",
        secondary_color: str = "#2B6CB0",
        language: str = "tr",
        custom_instructions: str | None = None,
    ) -> CompanyProfile:
        slug = CompanyProfile.validate_slug(company_id or slugify_company_name(display_name))
        profile_dir = self.guard.resolve_inside(self._profile_rel(slug))
        if (profile_dir / "profile.yaml").exists():
            raise ValueError(f"Company profile '{slug}' already exists.")

        for sub in PROFILE_SUBDIRS:
            self.guard.ensure_dir(self._profile_rel(slug, sub))

        profile = CompanyProfile(
            company_id=slug,
            display_name=display_name.strip(),
            sector=sector.strip() or "Finans & Kurumsal Strateji",
            brand_color=brand_color,
            secondary_color=secondary_color,
            language="en" if language == "en" else "tr",
            custom_instructions=custom_instructions
            or "Türkçe finansal raporlamada net, ölçülü, veriye dayalı ve üst yönetime hazır kurumsal dil kullan.",
        )
        self.save_profile(profile)
        self.guard.audit("PROFILE_CREATE", f"Created isolated profile '{slug}'")
        return profile

    def save_profile(self, profile: CompanyProfile) -> CompanyProfile:
        for sub in PROFILE_SUBDIRS:
            self.guard.ensure_dir(self._profile_rel(profile.company_id, sub))
        yaml_text = yaml.safe_dump(profile.model_dump(), allow_unicode=True, sort_keys=False)
        self.guard.write_text(self._profile_rel(profile.company_id, "profile.yaml"), yaml_text)
        return profile

    def get_profile(self, company_id: str) -> CompanyProfile:
        cfg_rel = self._profile_rel(company_id, "profile.yaml")
        cfg_path = self.guard.resolve_inside(cfg_rel)
        if not cfg_path.exists():
            raise FileNotFoundError(f"Company profile '{company_id}' not found.")
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        return CompanyProfile(**raw)

    def list_profiles(self, *, include_archived: bool = False) -> list[CompanyProfile]:
        profiles_dir = self.guard.ensure_dir("profiles")
        result: list[CompanyProfile] = []
        for entry in sorted(profiles_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            cfg = entry / "profile.yaml"
            if not cfg.exists():
                continue
            try:
                raw = yaml.safe_load(self.guard.read_text(cfg)) or {}
                prof = CompanyProfile(**raw)
                if include_archived or not prof.archived:
                    result.append(prof)
            except Exception:
                continue
        return result

    def clone_profile(self, source_company_id: str, new_display_name: str, new_company_id: str | None = None) -> CompanyProfile:
        src = self.get_profile(source_company_id)
        target_slug = CompanyProfile.validate_slug(new_company_id or slugify_company_name(new_display_name))
        profile_dir = self.guard.resolve_inside(self._profile_rel(target_slug))
        if (profile_dir / "profile.yaml").exists():
            raise ValueError(f"Company profile '{target_slug}' already exists.")

        for sub in PROFILE_SUBDIRS:
            self.guard.ensure_dir(self._profile_rel(target_slug, sub))

        cloned_data = src.model_dump()
        cloned_data["company_id"] = target_slug
        cloned_data["display_name"] = new_display_name.strip()
        cloned_data["archived"] = False
        created = CompanyProfile(**cloned_data)
        self.save_profile(created)

        # Copy knowledge and templates within workspace guard
        for folder in ("knowledge", "templates"):
            src_folder = self.guard.resolve_inside(self._profile_rel(src.company_id, folder))
            dst_folder = self.guard.resolve_inside(self._profile_rel(created.company_id, folder))
            for item in src_folder.iterdir():
                if item.is_file():
                    self.guard.write_bytes(dst_folder / item.name, item.read_bytes())
        self.guard.audit("PROFILE_CLONE", f"Cloned '{src.company_id}' -> '{created.company_id}'")
        return created

    def archive_profile(self, company_id: str, archived: bool = True) -> CompanyProfile:
        prof = self.get_profile(company_id)
        prof.archived = archived
        return self.save_profile(prof)

    def get_active_company_id(self) -> str:
        ptr = self.guard.resolve_inside(self.ACTIVE_PROFILE_FILE)
        if ptr.exists():
            val = ptr.read_text(encoding="utf-8").strip()
            if val:
                try:
                    self.get_profile(val)
                    return val
                except Exception:
                    pass
        profiles = self.list_profiles(include_archived=False)
        if profiles:
            self.set_active_company_id(profiles[0].company_id)
            return profiles[0].company_id
        return self.ensure_default_profile().company_id

    def set_active_company_id(self, company_id: str) -> CompanyProfile:
        prof = self.get_profile(company_id)
        self.guard.write_text(self.ACTIVE_PROFILE_FILE, prof.company_id)
        return prof

    def company_dir(self, company_id: str, subpath: str = "") -> Path:
        return self.guard.ensure_dir(self._profile_rel(company_id, subpath))

    def save_training_document(self, company_id: str, filename: str, data: bytes) -> Path:
        self.get_profile(company_id)
        dest_rel = self._profile_rel(company_id, "documents")
        saved = self.guard.copy_from_user_upload(
            filename=filename,
            data=data,
            dest_dir=dest_rel,
            allowed_extensions=ALLOWED_DOC_EXTENSIONS,
        )
        self.guard.audit("DOC_UPLOAD", f"Uploaded training doc '{saved.name}' to '{company_id}'")
        return saved

    def list_training_documents(self, company_id: str) -> list[dict[str, object]]:
        docs_dir = self.company_dir(company_id, "documents")
        items: list[dict[str, object]] = []
        for path in sorted(docs_dir.iterdir(), key=lambda p: p.name.lower()):
            if path.is_file() and path.suffix.lower() in ALLOWED_DOC_EXTENSIONS:
                stat_res = path.stat()
                items.append(
                    {
                        "filename": path.name,
                        "size_bytes": stat_res.st_size,
                        "extension": path.suffix.lower(),
                        "rel_path": self.guard.relative_path(path),
                    }
                )
        return items

    def delete_training_document(self, company_id: str, filename: str) -> None:
        clean_name = Path(filename.replace("\\", "/")).name
        target_rel = self._profile_rel(company_id, f"documents/{clean_name}")
        self.guard.remove_file(target_rel)

    def save_company_template(self, company_id: str, filename: str, data: bytes) -> Path:
        self.get_profile(company_id)
        dest_rel = self._profile_rel(company_id, "templates")
        return self.guard.copy_from_user_upload(
            filename="company_template.docx" if Path(filename).suffix.lower() == ".docx" else filename,
            data=data,
            dest_dir=dest_rel,
            allowed_extensions=ALLOWED_TEMPLATE_EXTENSIONS,
        )

    def save_company_logo(self, company_id: str, filename: str, data: bytes) -> Path:
        self.get_profile(company_id)
        ext = Path(filename).suffix.lower()
        dest_rel = self._profile_rel(company_id, "templates")
        return self.guard.copy_from_user_upload(
            filename=f"logo{ext}",
            data=data,
            dest_dir=dest_rel,
            allowed_extensions=ALLOWED_LOGO_EXTENSIONS,
        )

    def save_extracted_logo(self, company_id: str, png_bytes: bytes) -> Path:
        self.get_profile(company_id)
        dest_rel = self._profile_rel(company_id, "templates/extracted_logo.png")
        return self.guard.write_bytes(dest_rel, png_bytes, max_bytes=15 * 1024 * 1024)

    def get_custom_template_path(self, company_id: str) -> Path | None:
        tpl_path = self.guard.resolve_inside(self._profile_rel(company_id, "templates/company_template.docx"))
        return tpl_path if tpl_path.exists() else None

    def get_logo_path(self, company_id: str) -> Path | None:
        templates_dir = self.company_dir(company_id, "templates")
        for ext in (".png", ".jpg", ".jpeg"):
            candidate = self.guard.resolve_inside(templates_dir / f"logo{ext}")
            if candidate.exists():
                return candidate
        extracted = self.guard.resolve_inside(templates_dir / "extracted_logo.png")
        if extracted.exists():
            return extracted
        return None

    def list_output_reports(self, company_id: str) -> list[dict[str, object]]:
        out_dir = self.company_dir(company_id, "output")
        reports: list[dict[str, object]] = []
        for path in sorted(out_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.is_file() and path.suffix.lower() == ".docx":
                st = path.stat()
                reports.append(
                    {
                        "filename": path.name,
                        "size_bytes": st.st_size,
                        "rel_path": self.guard.relative_path(path),
                        "modified_ts": st.st_mtime,
                    }
                )
        return reports

    def export_company_pack(self, company_id: str) -> Path:
        """Export a portable Company Pack ZIP strictly inside the company's output directory."""
        prof = self.get_profile(company_id)
        pack_rel = self._profile_rel(prof.company_id, f"output/{prof.company_id}_company_pack.zip")
        pack_path = self.guard.resolve_inside(pack_rel)
        pack_path.parent.mkdir(parents=True, exist_ok=True)
        prof_root = self.guard.resolve_inside(self._profile_rel(prof.company_id))

        with zipfile.ZipFile(pack_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            cfg = self.guard.resolve_inside(prof_root / "profile.yaml")
            zf.write(cfg, arcname="profile.yaml")
            for sub in ("documents", "knowledge", "templates"):
                sub_dir = self.guard.resolve_inside(prof_root / sub)
                for p in sub_dir.rglob("*"):
                    if p.is_file():
                        arc = p.relative_to(prof_root).as_posix()
                        zf.write(p, arcname=arc)

        self.guard.audit("PACK_EXPORT", f"Exported company pack {self.guard.relative_path(pack_path)}")
        return pack_path

    def import_company_pack(
        self,
        zip_bytes: bytes,
        target_company_id: str | None = None,
        *,
        overwrite: bool = False,
    ) -> CompanyProfile:
        """Safely import a Company Pack ZIP with anti-ZipSlip, extension allowlist, and overwrite protection."""
        tok = uuid.uuid4().hex
        tmp_zip_rel = Path(".cache") / f"import_pack_{tok}.zip"
        tmp_extract_rel = Path(".cache") / f"import_pack_extract_{tok}"
        tmp_zip = self.guard.write_bytes(tmp_zip_rel, zip_bytes, max_bytes=100 * 1024 * 1024)

        try:
            extract_dir = self.guard.ensure_dir(tmp_extract_rel)
            safe_extract_zip(self.guard, tmp_zip, extract_dir)
            cfg_candidate = self.guard.resolve_inside(extract_dir / "profile.yaml")
            if not cfg_candidate.exists():
                raise SecurityBoundaryError("Invalid Company Pack ZIP: missing profile.yaml.")

            raw_cfg = yaml.safe_load(cfg_candidate.read_text(encoding="utf-8")) or {}
            slug = CompanyProfile.validate_slug(target_company_id or raw_cfg.get("company_id", "imported-company"))
            existing_cfg = self.guard.resolve_inside(self._profile_rel(slug, "profile.yaml"))
            if existing_cfg.exists() and not overwrite:
                raise ValueError(
                    f"Company profile '{slug}' already exists. Provide a new target_company_id or set overwrite=True."
                )

            raw_cfg["company_id"] = slug
            profile = CompanyProfile(**raw_cfg)

            allowed_by_folder: dict[str, set[str]] = {
                "documents": ALLOWED_DOC_EXTENSIONS,
                "knowledge": ALLOWED_KNOWLEDGE_EXTENSIONS,
                "templates": ALLOWED_TEMPLATE_EXTENSIONS | ALLOWED_LOGO_EXTENSIONS,
            }

            # Validate all extracted files strictly before writing into target profile
            validated_files: list[tuple[Path, Path]] = []
            for extracted_file in extract_dir.rglob("*"):
                if not extracted_file.is_file():
                    continue
                rel_inside = extracted_file.relative_to(extract_dir)
                parts = rel_inside.parts
                if parts == ("profile.yaml",):
                    continue
                if len(parts) < 2 or parts[0] not in allowed_by_folder:
                    self.guard.audit("PACK_REJECT", f"Disallowed pack entry path: {rel_inside.as_posix()}", status="BLOCK")
                    raise SecurityBoundaryError(f"Disallowed file path in Company Pack: {rel_inside.as_posix()}")
                ext = extracted_file.suffix.lower()
                if ext not in allowed_by_folder[parts[0]]:
                    self.guard.audit(
                        "PACK_REJECT",
                        f"Disallowed extension {ext} in {parts[0]}/: {rel_inside.as_posix()}",
                        status="BLOCK",
                    )
                    raise SecurityBoundaryError(
                        f"Disallowed file extension '{ext}' in '{parts[0]}/': {extracted_file.name}"
                    )
                dest = self.guard.resolve_inside(self._profile_rel(slug, rel_inside.as_posix()))
                validated_files.append((extracted_file, dest))

            self.save_profile(profile)
            for src_file, dest in validated_files:
                self.guard.write_bytes(dest, src_file.read_bytes())

            self.guard.audit("PACK_IMPORT", f"Imported company pack into '{slug}'")
            return profile
        finally:
            self.guard.remove_file(tmp_zip_rel)
            extract_dir = self.guard.resolve_inside(tmp_extract_rel)
            if extract_dir.exists():
                for child in sorted(extract_dir.rglob("*"), reverse=True):
                    if child.is_file() or child.is_symlink():
                        child.unlink()
                    elif child.is_dir():
                        child.rmdir()
                extract_dir.rmdir()
