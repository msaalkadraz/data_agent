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


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_std_streams()
    raise SystemExit(launcher_main())
