"""Single-folder workspace initialization and immutable runtime bootstrap."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .sandbox import SecurityBoundaryError, WorkspaceGuard

WORKSPACE_SUBDIRS = ("data", "profiles", ".cache", "logs")
DEFAULT_POINTER_FILENAME = ".workspace_root"


def _package_project_root() -> Path | None:
    if getattr(sys, "frozen", False):
        return None
    # .../data_agent/src/macro_agent/security/bootstrap.py -> .../data_agent (editable/source checkout only)
    resolved = Path(__file__).resolve()
    if len(resolved.parents) > 3:
        candidate = resolved.parents[3]
        if (candidate / "pyproject.toml").exists():
            return candidate
    return None


def _user_config_pointer_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "macro-report-agent" / "workspace_root"


class WorkspaceRuntime:
    """Process-scoped locked workspace runtime.

    Once constructed, `workspace_root` cannot be modified via runtime API calls.
    """

    def __init__(self, workspace_root: str | Path) -> None:
        self._guard = WorkspaceGuard(workspace_root)
        self._workspace_root = self._guard.root
        for sub in WORKSPACE_SUBDIRS:
            self._guard.ensure_dir(sub)
        self._guard.audit("RUNTIME_BOOT", f"Locked workspace root at {self._workspace_root}")

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    @workspace_root.setter
    def workspace_root(self, _value: object) -> None:
        self._guard.audit("WORKSPACE_CHANGE_ATTEMPT", "Blocked attempt to mutate locked WORKSPACE_ROOT", status="BLOCK")
        raise SecurityBoundaryError("WORKSPACE_ROOT is locked at runtime and cannot be modified.")

    @property
    def guard(self) -> WorkspaceGuard:
        return self._guard

    def assert_locked_root_unchanged(self, requested_root: str | Path | None = None) -> None:
        if requested_root is not None:
            self._guard.audit(
                "WORKSPACE_CHANGE_ATTEMPT",
                f"Blocked runtime request to change WORKSPACE_ROOT to {requested_root}",
                status="BLOCK",
            )
            raise SecurityBoundaryError(
                "WORKSPACE_ROOT is locked for this installation and cannot be changed at runtime."
            )


def init_workspace(
    workspace_path: str | Path,
    *,
    write_pointer_in_project: bool = True,
    pointer_path: Path | None = None,
    onboarding_completed: bool = True,
) -> WorkspaceRuntime:
    """Initialize and lock a single workspace folder with required subdirectories."""
    target = Path(workspace_path).expanduser().resolve(strict=False)
    target.mkdir(parents=True, exist_ok=True)
    guard = WorkspaceGuard(target)

    for sub in WORKSPACE_SUBDIRS:
        guard.ensure_dir(sub)

    lock_info = {
        "workspace_root": str(guard.root),
        "initialized_at": datetime.now(timezone.utc).isoformat(),
        "version": "0.1.0",
        "onboarding_completed": onboarding_completed,
    }
    guard.write_text(".workspace_lock.json", json.dumps(lock_info, indent=2, ensure_ascii=False))
    guard.audit("WORKSPACE_INIT", f"Initialized single locked workspace at {guard.root}")

    if write_pointer_in_project:
        if pointer_path is not None:
            ptr = pointer_path
        else:
            pkg_root = _package_project_root()
            if pkg_root is not None and os.access(pkg_root, os.W_OK):
                ptr = pkg_root / DEFAULT_POINTER_FILENAME
            else:
                ptr = _user_config_pointer_path()
        ptr.parent.mkdir(parents=True, exist_ok=True)
        ptr.write_text(str(guard.root) + "\n", encoding="utf-8")

    return WorkspaceRuntime(guard.root)


def is_onboarding_completed(workspace_root: str | Path) -> bool:
    """Return True if workspace folder lock has finalized first-run onboarding."""
    lock_file = Path(workspace_root) / ".workspace_lock.json"
    if not lock_file.exists():
        return True
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        return bool(data.get("onboarding_completed", True))
    except Exception:
        return True


def mark_onboarding_completed(runtime: WorkspaceRuntime) -> None:
    lock_file = runtime.guard.resolve_inside(".workspace_lock.json")
    data: dict[str, object] = {}
    if lock_file.exists():
        try:
            data = json.loads(lock_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["workspace_root"] = str(runtime.workspace_root)
    data["onboarding_completed"] = True
    data.setdefault("initialized_at", datetime.now(timezone.utc).isoformat())
    runtime.guard.write_text(".workspace_lock.json", json.dumps(data, indent=2, ensure_ascii=False))
    runtime.guard.audit("ONBOARDING_LOCK", f"Finalized secure workspace lock at {runtime.workspace_root}")


def resolve_configured_workspace(explicit_workspace: str | Path | None = None) -> Path:
    """Determine WORKSPACE_ROOT cleanly from CLI flag, env var, or local pointer file."""
    if explicit_workspace:
        return Path(explicit_workspace).expanduser().resolve(strict=False)

    env_val = os.environ.get("DATA_AGENT_WORKSPACE", "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve(strict=False)

    cwd_ptr = Path.cwd() / DEFAULT_POINTER_FILENAME
    if cwd_ptr.exists():
        val = cwd_ptr.read_text(encoding="utf-8").strip()
        if val:
            return Path(val).expanduser().resolve(strict=False)

    pkg_root = _package_project_root()
    if pkg_root is not None:
        pkg_ptr = pkg_root / DEFAULT_POINTER_FILENAME
        if pkg_ptr.exists():
            val = pkg_ptr.read_text(encoding="utf-8").strip()
            if val:
                return Path(val).expanduser().resolve(strict=False)

    user_ptr = _user_config_pointer_path()
    if user_ptr.exists():
        val = user_ptr.read_text(encoding="utf-8").strip()
        if val:
            return Path(val).expanduser().resolve(strict=False)

    raise SecurityBoundaryError(
        "No WORKSPACE_ROOT configured. Run `macro-agent init --workspace /path/to/folder` "
        "or set DATA_AGENT_WORKSPACE."
    )


def load_workspace_runtime(explicit_workspace: str | Path | None = None) -> WorkspaceRuntime:
    """Resolve and boot the immutable WorkspaceRuntime."""
    root = resolve_configured_workspace(explicit_workspace)
    if not root.exists():
        raise SecurityBoundaryError(
            f"Configured WORKSPACE_ROOT does not exist: {root}. Run `macro-agent init --workspace {root}` first."
        )
    return WorkspaceRuntime(root)
