"""Build Windows and macOS portable ZIPs and native installers (.exe / .pkg) from data_agent_git."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".venv", "venv", "build", "dist", "releases", ".git"}
SKIP_FILES = {".workspace_root", ".DS_Store", "Thumbs.db"}


def _iter_clean_files(root: Path):
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        rel_dir = Path(cur).relative_to(root)
        for fname in sorted(files):
            if fname in SKIP_FILES or fname.endswith((".pyc", ".pyo")):
                continue
            yield Path(cur) / fname, rel_dir / fname


def _populate_platform_stage(repo_root: Path, stage: Path, platform_name: str) -> None:
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    for sub in ("src", "tests"):
        for src_file, rel_path in _iter_clean_files(repo_root / sub):
            dst = stage / sub / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)

    for top_file in ("pyproject.toml", "LICENSE", "README.md"):
        src_top = repo_root / top_file
        if src_top.exists():
            shutil.copy2(src_top, stage / top_file)

    inst_dir = repo_root / "installers" / platform_name
    for item in sorted(inst_dir.iterdir()):
        if item.name in {"setup_stub.c", "pkg_scripts"} or item.is_dir():
            continue
        dst = stage / item.name
        shutil.copy2(item, dst)
        if dst.suffix in {".command", ".sh"}:
            dst.chmod(0o755)


def _zip_directory(src_dir: Path, out_zip: Path, *, macos_exec_mode: bool = False) -> bytes:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path, rel_path in _iter_clean_files(src_dir):
            arc = rel_path.as_posix()
            if macos_exec_mode and file_path.suffix in {".command", ".sh"}:
                info = zipfile.ZipInfo(arc)
                info.external_attr = (0o100755 & 0xFFFF) << 16
                zf.writestr(info, file_path.read_bytes())
            else:
                zf.write(file_path, arcname=arc)
    return out_zip.read_bytes()


def build_windows(repo_root: Path, out_dir: Path, version: str, *, zig_python: str) -> list[Path]:
    created: list[Path] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        stage = tmp_path / "win_stage"
        _populate_platform_stage(repo_root, stage, "windows")

        zip_out = out_dir / f"DataAgent-Windows-Portable-v{version}.zip"
        zip_bytes = _zip_directory(stage, zip_out)
        created.append(zip_out)

        inc_dir = tmp_path / "inc"
        inc_dir.mkdir(parents=True)
        hex_rows = [
            "    " + ", ".join(f"0x{b:02x}" for b in zip_bytes[i : i + 16]) + ","
            for i in range(0, len(zip_bytes), 16)
        ]
        header_txt = (
            "static const unsigned char BUNDLE_ZIP[] = {\n"
            + "\n".join(hex_rows)
            + f"\n}};\nstatic const unsigned int BUNDLE_ZIP_LEN = {len(zip_bytes)}u;\n"
        )
        (inc_dir / "bundle_payload.h").write_text(header_txt, encoding="utf-8")

        exe_out = out_dir / "DataAgentSetup-x64.exe"
        stub_c = repo_root / "installers" / "windows" / "setup_stub.c"
        subprocess.run(
            [
                zig_python,
                "-m",
                "ziglang",
                "cc",
                "-target",
                "x86_64-windows-gnu",
                "-Os",
                "-s",
                f"-I{inc_dir}",
                "-o",
                str(exe_out),
                str(stub_c),
            ],
            check=True,
        )
        created.append(exe_out)
    return created


def build_macos(
    repo_root: Path,
    out_dir: Path,
    version: str,
    *,
    pkg_builder_bin: str = "",
) -> list[Path]:
    created: list[Path] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        stage = tmp_path / "macos_stage"
        _populate_platform_stage(repo_root, stage, "macos")

        zip_out = out_dir / f"DataAgent-macOS-Portable-v{version}.zip"
        _zip_directory(stage, zip_out, macos_exec_mode=True)
        created.append(zip_out)

        scripts_src = repo_root / "installers" / "macos" / "pkg_scripts"
        scripts_tmp = tmp_path / "pkg_scripts"
        shutil.copytree(scripts_src, scripts_tmp)
        for sf in scripts_tmp.iterdir():
            if sf.is_file():
                sf.chmod(sf.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        pkg_out = out_dir / "DataAgentSetup-macOS.pkg"
        if sys.platform == "darwin" and shutil.which("pkgbuild") and shutil.which("productbuild"):
            comp_pkg = tmp_path / "MacroDataAgent.pkg"
            subprocess.run(
                [
                    "pkgbuild",
                    "--root",
                    str(stage),
                    "--scripts",
                    str(scripts_tmp),
                    "--identifier",
                    "com.local.macro-data-agent",
                    "--version",
                    version,
                    "--install-location",
                    "/Applications/MacroDataAgent",
                    str(comp_pkg),
                ],
                check=True,
            )
            dist_xml = tmp_path / "Distribution.xml"
            dist_xml.write_text(
                f'''<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
    <title>Macro Data Agent (Financial Intelligence)</title>
    <domains enable_localSystem="true" enable_currentUserHome="true"/>
    <options customize="never" require-scripts="false" hostArchitectures="x86_64,arm64"/>
    <choices-outline>
        <line choice="default">
            <line choice="com.local.macro-data-agent"/>
        </line>
    </choices-outline>
    <choice id="default"/>
    <choice id="com.local.macro-data-agent" visible="false">
        <pkg-ref id="com.local.macro-data-agent"/>
    </choice>
    <pkg-ref id="com.local.macro-data-agent" version="{version}" onConclusion="none">#MacroDataAgent.pkg</pkg-ref>
</installer-gui-script>
''',
                encoding="utf-8",
            )
            subprocess.run(
                [
                    "productbuild",
                    "--distribution",
                    str(dist_xml),
                    "--package-path",
                    str(tmp_path),
                    str(pkg_out),
                ],
                check=True,
            )
            created.append(pkg_out)
        elif pkg_builder_bin and Path(pkg_builder_bin).exists():
            subprocess.run(
                [pkg_builder_bin, str(stage), str(scripts_tmp), str(pkg_out)],
                check=True,
            )
            created.append(pkg_out)
    return created


def write_checksums(out_dir: Path) -> Path:
    lines: list[str] = []
    for p in sorted(out_dir.iterdir()):
        if not p.is_file() or p.name == "SHA256SUMS.txt":
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{digest}  {p.name}")
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return sums_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Windows and macOS installers and portable ZIPs.")
    parser.add_argument("--target", choices=["all", "windows", "macos"], default="all")
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--out-dir", default="releases")
    parser.add_argument("--zig-python", default=sys.executable)
    parser.add_argument("--pkg-builder-bin", default="")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    out_dir = (repo_root / args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    built: list[Path] = []
    if args.target in {"all", "windows"}:
        built.extend(build_windows(repo_root, out_dir, args.version, zig_python=args.zig_python))
    if args.target in {"all", "macos"}:
        built.extend(build_macos(repo_root, out_dir, args.version, pkg_builder_bin=args.pkg_builder_bin))
    sums = write_checksums(out_dir)
    for item in built + [sums]:
        print("BUILT:", item, item.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
