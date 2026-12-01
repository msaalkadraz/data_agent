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

    for subpkg in ("macro_agent", "uvicorn", "fastapi", "pdfplumber", "pdfminer", "cryptography", "docx", "docxtpl", "certifi"):
        args.extend(["--collect-submodules", subpkg])
    for datapkg in ("cryptography", "certifi"):
        args.extend(["--collect-all", datapkg])
    return args


def _has_ssl_symbol(dylib_path: Path, symbol: str = "_SSL_get0_group_name") -> bool:
    if not dylib_path.exists():
        return False
    res = subprocess.run(["nm", "-gU", str(dylib_path)], capture_output=True, text=True)
    return symbol in res.stdout


def _fix_macos_app_bundle(app_bundle: Path) -> None:
    """Ensure bundled libssl/libcrypto satisfy cryptography _rust.abi3.so and refresh ad-hoc signature."""
    fw_dir = app_bundle / "Contents" / "Frameworks"
    target_ssl = fw_dir / "libssl.3.dylib"
    target_crypto = fw_dir / "libcrypto.3.dylib"

    if target_ssl.exists() and not _has_ssl_symbol(target_ssl):
        candidates: list[Path] = []
        try:
            import cryptography

            croot = Path(cryptography.__file__).resolve().parent
            for parent in (croot, croot.parent):
                for name in (".dylibs", "cryptography.libs"):
                    d = parent / name
                    if d.exists():
                        candidates.extend(sorted(d.glob("libssl*.dylib")))
        except Exception:
            pass
        for brew_dir in (Path("/opt/homebrew/opt/openssl@3/lib"), Path("/usr/local/opt/openssl@3/lib")):
            candidates.append(brew_dir / "libssl.3.dylib")

        replacement_ssl = next((c for c in candidates if _has_ssl_symbol(c)), None)
        if replacement_ssl is not None:
            print(f"Replacing outdated {target_ssl} with {replacement_ssl}")
            fw_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(replacement_ssl, target_ssl)
            replacement_crypto = replacement_ssl.parent / "libcrypto.3.dylib"
            if not replacement_crypto.exists():
                cryptos = sorted(replacement_ssl.parent.glob("libcrypto*.dylib"))
                if cryptos:
                    replacement_crypto = cryptos[0]
            if replacement_crypto.exists():
                shutil.copy2(replacement_crypto, target_crypto)
            subprocess.run(["install_name_tool", "-id", "@rpath/libssl.3.dylib", str(target_ssl)], check=False)
            # Rewrite any hardcoded Cellar/opt path in libssl.3.dylib to @loader_path/libcrypto.3.dylib
            ot = subprocess.run(["otool", "-L", str(target_ssl)], capture_output=True, text=True)
            for line in ot.stdout.splitlines()[1:]:
                dep = line.strip().split(" ", 1)[0]
                if "libcrypto" in dep and not dep.startswith(("@loader_path", "@rpath")):
                    subprocess.run(
                        ["install_name_tool", "-change", dep, "@loader_path/libcrypto.3.dylib", str(target_ssl)],
                        check=False,
                    )
            if target_crypto.exists():
                subprocess.run(["install_name_tool", "-id", "@rpath/libcrypto.3.dylib", str(target_crypto)], check=False)

    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)], check=False)
    app_exe = app_bundle / "Contents" / "MacOS" / "Data Agent"
    subprocess.run([str(app_exe), "--help"], check=True)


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
        _fix_macos_app_bundle(app_bundle)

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
