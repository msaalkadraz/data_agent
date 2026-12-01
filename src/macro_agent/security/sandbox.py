"""Strict single-folder security sandbox, ZipSlip guard, SSRF validator, and audit log."""

from __future__ import annotations

import ipaddress
import os
import posixpath
import socket
import stat
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse


class SecurityBoundaryError(PermissionError):
    """Raised whenever an operation attempts to escape WORKSPACE_ROOT or violate SSRF rules."""


_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "169.254.169.254",
    "0.0.0.0",
    "::1",
}

_AUDIT_LOCK = threading.Lock()


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


_LOCAL_LLM_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_public_url(url: str, allow_local_llm: bool = False) -> str:
    """Validate URL scheme and destination against SSRF attacks.

    Blocks non-HTTP(S) schemes (file://, ftp://, data:, etc.), cloud metadata IPs
    (169.254.169.254), loopback, and private RFC1918 networks. When `allow_local_llm=True`
    (strictly for local Ollama), only explicit loopback hosts (`localhost`, `127.0.0.1`,
    `::1`) are permitted; metadata and RFC1918 private networks remain blocked.
    """
    raw = (url or "").strip()
    if not raw:
        raise SecurityBoundaryError("URL cannot be empty.")

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SecurityBoundaryError(f"Blocked unsupported URL scheme: {scheme or '<none>'}")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SecurityBoundaryError("Blocked URL without hostname.")

    if allow_local_llm and hostname in _LOCAL_LLM_HOSTS:
        return raw

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith((".local", ".internal", ".localhost")):
        raise SecurityBoundaryError(f"Blocked internal/metadata hostname: {hostname}")

    # Check literal IP address directly
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if _is_forbidden_ip(ip_obj):
            raise SecurityBoundaryError(f"Blocked non-public IP address: {hostname}")
    except ValueError:
        # Hostname is a domain name; check resolved IPs if DNS is reachable
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            for info in infos:
                resolved_ip = info[4][0].split("%")[0]
                ip_obj = ipaddress.ip_address(resolved_ip)
                if _is_forbidden_ip(ip_obj):
                    raise SecurityBoundaryError(
                        f"Blocked URL resolving to non-public IP ({resolved_ip}): {hostname}"
                    )
        except socket.gaierror:
            # Offline environments or mock tests cannot resolve public DNS;
            # literal and hostname blocklists still apply.
            pass

    return raw


class WorkspaceGuard:
    """Enforces that every filesystem read/write stays strictly inside `root`."""

    def __init__(self, root: str | Path) -> None:
        root_path = Path(root)
        if not root_path.exists():
            raise SecurityBoundaryError(f"Workspace root does not exist: {root_path}")
        if not root_path.is_dir():
            raise SecurityBoundaryError(f"Workspace root is not a directory: {root_path}")
        if root_path.is_symlink():
            # Allow if resolving symlink is used consistently, or inspect resolved path
            pass
        self.root: Path = root_path.resolve(strict=True)

    def _audit_unlocked(self, event: str, detail: str, status: str = "ALLOW") -> None:
        try:
            logs_dir = self.root / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_file = logs_dir / "security_audit.log"
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            safe_detail = detail.replace("\n", " ").replace("\r", " ")
            line = f"{ts} | {status} | {event} | {safe_detail}\n"
            with _AUDIT_LOCK:
                with open(log_file, "a", encoding="utf-8") as fh:
                    fh.write(line)
        except Exception:
            # Audit failure must never break the security block itself
            pass

    def audit(self, event: str, detail: str, status: str = "ALLOW") -> None:
        """Append an entry to <WORKSPACE_ROOT>/logs/security_audit.log."""
        self._audit_unlocked(event=event, detail=detail, status=status)

    def resolve_inside(self, relative_or_subpath: str | Path, *, audit_blocks: bool = True) -> Path:
        """Resolve `relative_or_subpath` and guarantee it remains inside `self.root`."""
        raw_str = str(relative_or_subpath)
        if "\x00" in raw_str:
            if audit_blocks:
                self._audit_unlocked("PATH_CHECK", f"NUL byte in path: {raw_str!r}", status="BLOCK")
            raise SecurityBoundaryError("Blocked NUL byte in path.")

        req_path = Path(relative_or_subpath)
        if req_path.is_absolute():
            # Support paths inside self.root even if an OS ancestor (like /tmp -> /private/tmp) is a symlink
            raw_parts: tuple[str, ...] | None = None
            if req_path.is_relative_to(self.root):
                raw_parts = req_path.relative_to(self.root).parts
            else:
                for anc in [req_path, *req_path.parents]:
                    try:
                        if anc.resolve(strict=False) == self.root:
                            raw_parts = req_path.relative_to(anc).parts
                            break
                    except OSError:
                        continue
            if raw_parts is None:
                norm_abs = Path(os.path.normpath(req_path))
                if audit_blocks:
                    self._audit_unlocked(
                        "PATH_TRAVERSAL",
                        f"Blocked path outside workspace: {relative_or_subpath} -> {norm_abs}",
                        status="BLOCK",
                    )
                raise SecurityBoundaryError(f"Blocked path outside workspace: {norm_abs}")
        else:
            raw_parts = req_path.parts

        # Walk raw components starting from self.root so OS symlinks above self.root are never tripped,
        # while any symlink or `..` escape inside self.root is immediately blocked.
        cur_raw = self.root
        for part in raw_parts:
            if part in ("", "."):
                continue
            if part == "..":
                if cur_raw == self.root:
                    if audit_blocks:
                        self._audit_unlocked(
                            "PATH_TRAVERSAL",
                            f"Blocked path outside workspace: {relative_or_subpath}",
                            status="BLOCK",
                        )
                    raise SecurityBoundaryError(f"Blocked path outside workspace: {relative_or_subpath}")
                cur_raw = cur_raw.parent
                continue
            cur_raw = cur_raw / part
            if cur_raw.is_symlink():
                target = cur_raw.resolve(strict=False)
                if not target.is_relative_to(self.root):
                    if audit_blocks:
                        self._audit_unlocked(
                            "SYMLINK_ESCAPE",
                            f"Blocked external symlink {cur_raw} -> {target}",
                            status="BLOCK",
                        )
                    raise SecurityBoundaryError(f"Blocked external symlink: {cur_raw}")

        candidate = cur_raw.resolve(strict=False)
        if not candidate.is_relative_to(self.root):
            if audit_blocks:
                self._audit_unlocked(
                    "PATH_TRAVERSAL",
                    f"Blocked path outside workspace: {relative_or_subpath} -> {candidate}",
                    status="BLOCK",
                )
            raise SecurityBoundaryError(f"Blocked path outside workspace: {candidate}")

        for parent in [candidate, *candidate.parents]:
            if parent == self.root:
                break
            if parent.is_symlink() and not parent.resolve(strict=False).is_relative_to(self.root):
                if audit_blocks:
                    self._audit_unlocked(
                        "SYMLINK_ESCAPE",
                        f"Blocked external symlink parent: {parent}",
                        status="BLOCK",
                    )
                raise SecurityBoundaryError(f"Blocked external symlink: {parent}")

        return candidate

    def relative_path(self, path: str | Path) -> str:
        """Return POSIX relative path inside WORKSPACE_ROOT."""
        resolved = self.resolve_inside(path)
        return resolved.relative_to(self.root).as_posix()

    def ensure_dir(self, relative_or_subpath: str | Path) -> Path:
        target = self.resolve_inside(relative_or_subpath)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def write_bytes(self, relative_or_subpath: str | Path, data: bytes, max_bytes: int | None = None) -> Path:
        if max_bytes is not None and len(data) > max_bytes:
            self.audit("WRITE_LIMIT", f"Exceeded {max_bytes} bytes for {relative_or_subpath}", status="BLOCK")
            raise SecurityBoundaryError(f"Payload exceeds maximum allowed size ({max_bytes} bytes).")
        target = self.resolve_inside(relative_or_subpath)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def write_text(self, relative_or_subpath: str | Path, text: str, encoding: str = "utf-8") -> Path:
        target = self.resolve_inside(relative_or_subpath)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding=encoding)
        return target

    def read_bytes(self, relative_or_subpath: str | Path) -> bytes:
        target = self.resolve_inside(relative_or_subpath)
        return target.read_bytes()

    def read_text(self, relative_or_subpath: str | Path, encoding: str = "utf-8") -> str:
        target = self.resolve_inside(relative_or_subpath)
        return target.read_text(encoding=encoding)

    def open_file(self, relative_or_subpath: str | Path, mode: str = "r", **kwargs: Any) -> IO[Any]:
        target = self.resolve_inside(relative_or_subpath)
        if any(flag in mode for flag in ("w", "a", "x", "+")):
            target.parent.mkdir(parents=True, exist_ok=True)
        return open(target, mode, **kwargs)

    def remove_file(self, relative_or_subpath: str | Path) -> None:
        target = self.resolve_inside(relative_or_subpath)
        if target.exists() and target.is_file():
            target.unlink()

    def copy_from_user_upload(
        self,
        filename: str,
        data: bytes,
        dest_dir: str | Path,
        allowed_extensions: set[str] | None = None,
        max_bytes: int = 50 * 1024 * 1024,
    ) -> Path:
        """Sanitize an uploaded filename and write it strictly inside `dest_dir`."""
        clean_name = Path(filename.replace("\\", "/")).name
        if not clean_name or clean_name in {".", ".."}:
            self.audit("UPLOAD_REJECT", f"Invalid filename: {filename!r}", status="BLOCK")
            raise SecurityBoundaryError(f"Invalid upload filename: {filename!r}")
        ext = Path(clean_name).suffix.lower()
        if allowed_extensions is not None and ext not in allowed_extensions:
            self.audit("UPLOAD_REJECT", f"Disallowed extension {ext} for {clean_name}", status="BLOCK")
            raise SecurityBoundaryError(f"File type '{ext}' is not permitted.")
        dest_folder = self.ensure_dir(dest_dir)
        target = self.resolve_inside(dest_folder / clean_name)
        return self.write_bytes(target, data, max_bytes=max_bytes)

    def read_audit_log(self, tail: int = 200) -> list[str]:
        log_path = self.resolve_inside("logs/security_audit.log")
        if not log_path.exists():
            return []
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-tail:]


def safe_extract_zip(
    guard: WorkspaceGuard,
    zip_path: str | Path,
    dest_dir: str | Path,
    *,
    max_files: int = 500,
    max_total_bytes: int = 100 * 1024 * 1024,
) -> list[Path]:
    """Extract a ZIP archive strictly inside `dest_dir` with ZipSlip, symlink, and zip-bomb checks."""
    resolved_zip = guard.resolve_inside(zip_path)
    resolved_dest = guard.ensure_dir(dest_dir)

    extracted: list[Path] = []
    created_dirs: list[Path] = []
    total_declared_size = 0
    cumulative_streamed = 0

    try:
        with zipfile.ZipFile(resolved_zip, "r") as zf:
            infos = zf.infolist()
            if len(infos) > max_files:
                guard.audit("ZIP_BOMB", f"Archive exceeded max_files={max_files}", status="BLOCK")
                raise SecurityBoundaryError(f"ZIP archive contains too many entries (max {max_files}).")

            for info in infos:
                # Block Unix symlinks stored inside zip external_attr
                unix_mode = info.external_attr >> 16
                if stat.S_ISLNK(unix_mode):
                    guard.audit("ZIP_SYMLINK", f"Blocked symlink entry in zip: {info.filename}", status="BLOCK")
                    raise SecurityBoundaryError(f"Blocked symlink in ZIP archive: {info.filename}")

                normalized = info.filename.replace("\\", "/")
                if (
                    normalized.startswith("/")
                    or (len(normalized) >= 2 and normalized[1] == ":")
                    or ".." in posixpath.normpath(normalized).split("/")
                    or normalized.startswith("../")
                    or "/../" in normalized
                ):
                    guard.audit("ZIPSLIP", f"Blocked ZipSlip entry: {info.filename}", status="BLOCK")
                    raise SecurityBoundaryError(f"Blocked ZipSlip path in ZIP archive: {info.filename}")

                total_declared_size += max(0, info.file_size)
                if total_declared_size > max_total_bytes:
                    guard.audit("ZIP_BOMB", f"Uncompressed size exceeded {max_total_bytes}", status="BLOCK")
                    raise SecurityBoundaryError(
                        f"ZIP archive exceeds uncompressed size limit ({max_total_bytes} bytes)."
                    )

                target = guard.resolve_inside(resolved_dest / normalized)
                if info.is_dir():
                    if not target.exists():
                        target.mkdir(parents=True, exist_ok=True)
                        created_dirs.append(target)
                    continue

                if not target.parent.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    created_dirs.append(target.parent)

                extracted.append(target)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        cumulative_streamed += len(chunk)
                        if cumulative_streamed > max_total_bytes:
                            guard.audit(
                                "ZIP_BOMB",
                                f"Cumulative streamed size exceeded {max_total_bytes}",
                                status="BLOCK",
                            )
                            raise SecurityBoundaryError(
                                f"ZIP archive stream exceeded uncompressed size limit ({max_total_bytes} bytes)."
                            )
                        dst.write(chunk)
    except Exception:
        for fpath in reversed(extracted):
            try:
                if fpath.exists() or fpath.is_symlink():
                    fpath.unlink()
            except OSError:
                pass
        for dpath in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                if dpath.exists() and dpath.is_dir() and not any(dpath.iterdir()):
                    dpath.rmdir()
            except OSError:
                pass
        raise

    guard.audit("ZIP_IMPORT", f"Safely extracted {len(extracted)} files to {guard.relative_path(resolved_dest)}")
    return extracted
