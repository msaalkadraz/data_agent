"""Build true zero-Python standalone installers via PyInstaller (+ Inno Setup / macOS pkgbuild+dmg)."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path


def _pyinstaller_common_args(repo_root: Path) -> list[str]:
    sep = ";" if os.name == "nt" else ":"
    src_pkg = repo_root / "src" / "macro_agent"
    data_specs = [
        (src_pkg / "web" / "static", "macro_agent/web/static"),
        (src_pkg / "renderer" / "templates" / "default_template.docx", "macro_agent/renderer/templates"),
        (src_pkg / "brain" / "knowledge" / "starter_financial_glossary.yaml", "macro_agent/brain/knowledge"),
    ]
    args: list[str] = [
        "--noconfirm",
        "--clean",
        "--paths",
        str(repo_root / "src"),
    ]
    for src, dst in data_specs:
        args.extend(["--add-data", f"{src}{sep}{dst}"])

    hidden = [
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "multipart",
        "python_multipart",
        "cryptography",
        "cryptography.fernet",
        "lxml._elementpath",
        "defusedxml",
        "pdfplumber",
        "pdfminer",
        "pdfminer.high_level",
        "pypdf",
        "docx",
        "docxtpl",
        "PIL",
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageFont",
        "apscheduler",
        "apscheduler.schedulers.background",
        "rapidfuzz",
        "keyring",
        "keyring.backends",
        "yaml",
        "rich",
        "httpx",
        "feedparser",
        "bs4",
        "tkinter",
        "tkinter.filedialog",
    ]
    for mod in hidden:
        args.extend(["--hidden-import", mod])

    for subpkg in ("macro_agent", "uvicorn", "fastapi", "pdfplumber", "pdfminer", "cryptography", "docx", "docxtpl"):
        args.extend(["--collect-submodules", subpkg])
    return args


def build_standalone(repo_root: Path, out_dir: Path, version: str, *, mode: str) -> list[Path]:
    import PyInstaller.__main__ as pyi

    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = repo_root / "build" / "pyinstaller_work"
    dist_dir = repo_root / "build" / "pyinstaller_dist"
    spec_dir = repo_root / "build" / "pyinstaller_spec"
    for d in (work_dir, dist_dir, spec_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    entry = repo_root / "packaging" / "pyinstaller_entry.py"
    common = _pyinstaller_common_args(repo_root)
    built: list[Path] = []

    if mode in {"onefile", "windows"}:
        name = "DataAgent-Portable-x64" if sys.platform.startswith("win") else "data_agent_standalone"
        pyi.run(
            [
                *common,
                "--onefile",
                "--console",
                "--name",
                name,
                "--workpath",
                str(work_dir / "onefile"),
                "--distpath",
                str(out_dir),
                "--specpath",
                str(spec_dir),
                str(entry),
            ]
        )
        ext = ".exe" if sys.platform.startswith("win") else ""
        built.append(out_dir / f"{name}{ext}")

    if mode == "windows":
        pyi.run(
            [
                *common,
                "--onedir",
                "--console",
                "--name",
                "data_agent",
                "--workpath",
                str(work_dir / "onedir"),
                "--distpath",
                str(dist_dir),
                "--specpath",
                str(spec_dir),
                str(entry),
            ]
        )
        iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
        if Path(iscc).exists():
            subprocess.run(
                [
                    str(iscc),
                    f"/DMyAppVersion={version}",
                    f"/DDistDir={dist_dir / 'data_agent'}",
                    f"/DOutputDir={out_dir}",
                    str(repo_root / "packaging" / "windows_installer.iss"),
                ],
                check=True,
            )
            built.append(out_dir / "DataAgentSetup-x64.exe")

    if mode == "macos":
        pyi.run(
            [
                *common,
                "--onedir",
                "--windowed",
                "--name",
                "Data Agent",
                "--osx-bundle-identifier",
                "com.local.macro-data-agent",
                "--workpath",
                str(work_dir / "macos_app"),
                "--distpath",
                str(dist_dir),
                "--specpath",
                str(spec_dir),
                str(entry),
            ]
        )
        app_bundle = dist_dir / "Data Agent.app"
        assert app_bundle.exists(), f"Missing PyInstaller .app bundle at {app_bundle}"

        pkg_root = work_dir / "pkg_root"
        (pkg_root / "Applications").mkdir(parents=True, exist_ok=True)
        shutil.copytree(app_bundle, pkg_root / "Applications" / "Data Agent.app", symlinks=True)

        scripts_dir = work_dir / "pkg_scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        post = scripts_dir / "postinstall"
        shutil.copy2(repo_root / "packaging" / "postinstall_standalone", post)
        post.chmod(post.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        comp_pkg = work_dir / "DataAgentComponent.pkg"
        subprocess.run(
            [
                "pkgbuild",
                "--component",
                str(pkg_root / "Applications" / "Data Agent.app"),
                "--install-location",
                "/Applications",
                "--scripts",
                str(scripts_dir),
                "--identifier",
                "com.local.macro-data-agent",
                "--version",
                version,
                str(comp_pkg),
            ],
            check=True,
        )
        out_pkg = out_dir / "DataAgentSetup-macOS.pkg"
        subprocess.run(
            [
                "productbuild",
                "--package",
                str(comp_pkg),
                str(out_pkg),
            ],
            check=True,
        )
        built.append(out_pkg)

        # Also package drag-and-drop macOS .dmg
        dmg_stage = work_dir / "dmg_stage"
        dmg_stage.mkdir(parents=True, exist_ok=True)
        shutil.copytree(app_bundle, dmg_stage / "Data Agent.app", symlinks=True)
        app_link = dmg_stage / "Applications"
        if not app_link.exists():
            os.symlink("/Applications", app_link)
        out_dmg = out_dir / "DataAgent-macOS.dmg"
        subprocess.run(
            [
                "hdiutil",
                "create",
                "-volname",
                "Data Agent",
                "-srcfolder",
                str(dmg_stage),
                "-ov",
                "-format",
                "UDZO",
                str(out_dmg),
            ],
            check=True,
        )
        built.append(out_dmg)

    return built


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone PyInstaller installers.")
    parser.add_argument("--mode", choices=["onefile", "windows", "macos"], required=True)
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--out-dir", default="releases_standalone")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    out_dir = (repo_root / args.out_dir).resolve()
    files = build_standalone(repo_root, out_dir, args.version, mode=args.mode)
    for f in files:
        print("STANDALONE_BUILT:", f, f.stat().st_size if f.exists() else 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
