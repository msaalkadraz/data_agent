"""Security sandbox, ZipSlip, SSRF, and WORKSPACE_ROOT lock tests."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from macro_agent.profiles.manager import ProfileManager
from macro_agent.security.bootstrap import WorkspaceRuntime, init_workspace
from macro_agent.security.sandbox import (
    SecurityBoundaryError,
    WorkspaceGuard,
    safe_extract_zip,
    validate_public_url,
)


def test_workspace_guard_blocks_traversal_and_absolute_escape(tmp_path: Path) -> None:
    ws = tmp_path / "locked_ws"
    ws.mkdir()
    guard = WorkspaceGuard(ws)

    # Inside paths succeed
    ok_path = guard.resolve_inside("profiles/acme/output/report.docx")
    assert ok_path.is_relative_to(ws.resolve())

    # Parent traversal blocked
    with pytest.raises(SecurityBoundaryError):
        guard.resolve_inside("../../etc/passwd")

    with pytest.raises(SecurityBoundaryError):
        guard.resolve_inside("profiles/../../../tmp/evil.txt")

    # External absolute path blocked
    with pytest.raises(SecurityBoundaryError):
        guard.resolve_inside("/etc/passwd")

    # Audit log recorded inside locked workspace only
    logs = guard.read_audit_log()
    assert any("PATH_TRAVERSAL" in line and "BLOCK" in line for line in logs)


def test_workspace_guard_blocks_external_symlink(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("top secret", encoding="utf-8")

    evil_link = ws / "escape_link"
    evil_link.symlink_to(outside)

    guard = WorkspaceGuard(ws)
    with pytest.raises(SecurityBoundaryError):
        guard.resolve_inside("escape_link")


def test_safe_extract_zip_blocks_zipslip(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    guard = WorkspaceGuard(ws)
    guard.ensure_dir(".cache")

    zip_file = guard.resolve_inside(".cache/evil_zipslip.zip")
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.writestr("../../outside.txt", "pwned")

    with pytest.raises(SecurityBoundaryError):
        safe_extract_zip(guard, zip_file, "profiles/demo/documents")

    assert not (tmp_path / "outside.txt").exists()


def test_ssrf_url_validator() -> None:
    assert validate_public_url("https://www.bis.org/doclist/bispapers.rss") == "https://www.bis.org/doclist/bispapers.rss"
    assert validate_public_url("http://127.0.0.1:11434", allow_local_llm=True) == "http://127.0.0.1:11434"

    for bad_url in [
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8765/api/health",
        "http://localhost/admin",
        "http://10.0.0.1/internal",
        "http://192.168.1.50/router",
    ]:
        with pytest.raises(SecurityBoundaryError):
            validate_public_url(bad_url)


def test_workspace_runtime_is_immutable(tmp_path: Path) -> None:
    ws = tmp_path / "ws_immutable"
    rt = init_workspace(ws, write_pointer_in_project=False)
    assert rt.workspace_root == ws.resolve()
    for sub in ("data", "profiles", ".cache", "logs"):
        assert (rt.workspace_root / sub).is_dir()

    with pytest.raises(SecurityBoundaryError):
        rt.workspace_root = tmp_path / "other"  # type: ignore[misc]

    with pytest.raises(SecurityBoundaryError):
        rt.assert_locked_root_unchanged(str(tmp_path / "other"))


def test_profile_pack_export_and_safe_import(tmp_path: Path) -> None:
    ws = tmp_path / "ws_pack"
    rt = init_workspace(ws, write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    src = pm.create_profile("Acme Holding", sector="Bankacılık")
    pm.save_training_document(src.company_id, "ornek.txt", "Kurumsal finansal rapor özeti.".encode("utf-8"))

    pack_path = pm.export_company_pack(src.company_id)
    assert pack_path.is_relative_to(rt.workspace_root)
    imported = pm.import_company_pack(pack_path.read_bytes(), target_company_id="acme-clone")
    assert imported.company_id == "acme-clone"
    docs = pm.list_training_documents("acme-clone")
    assert len(docs) == 1
    assert docs[0]["filename"] == "ornek.txt"
