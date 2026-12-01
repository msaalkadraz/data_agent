"""Frozen PyInstaller entrypoint for standalone Windows/macOS/Linux executables."""

from __future__ import annotations

import multiprocessing
import os
import sys

from macro_agent.cli import launcher_main


def _ensure_std_streams() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _ensure_ssl_certs() -> None:
    if not os.environ.get("SSL_CERT_FILE"):
        try:
            import certifi

            os.environ["SSL_CERT_FILE"] = certifi.where()
        except Exception:
            pass


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_std_streams()
    _ensure_ssl_certs()
    raise SystemExit(launcher_main())
