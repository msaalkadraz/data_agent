"""Encrypted secret management kept strictly inside WORKSPACE_ROOT (or OS keyring)."""

from __future__ import annotations

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from macro_agent.security.sandbox import WorkspaceGuard


class SecretStore:
    """Stores BYOK API keys, SMTP passwords, and webhook secrets safely.

    Tries OS `keyring` when available and `use_keyring=True`; otherwise (or on any
    keyring backend error) encrypts secrets with Fernet inside
    `<WORKSPACE_ROOT>/data/credentials.enc`. Never touches `~/.macro-agent` or `/tmp`.
    """

    KEY_FILE = "data/.secret.key"
    VAULT_FILE = "data/credentials.enc"
    SERVICE_NAME = "macro-report-agent"

    def __init__(self, guard: WorkspaceGuard, *, use_keyring: bool = False) -> None:
        self.guard = guard
        self.use_keyring = bool(use_keyring) and self.is_keyring_available()
        self.guard.ensure_dir("data")

    @staticmethod
    def is_keyring_available() -> bool:
        """Check gracefully whether a usable OS keyring backend exists (safe on headless Linux)."""
        try:
            import keyring
            from keyring.backends import fail

            backend = keyring.get_keyring()
            if isinstance(backend, fail.Keyring):
                return False
            # Also reject null/chainer with no viable backend
            name = type(backend).__name__.lower()
            if "fail" in name or "null" in name:
                return False
            return True
        except Exception:
            return False

    def _get_fernet(self) -> Fernet:
        key_path = self.guard.resolve_inside(self.KEY_FILE)
        if not key_path.exists():
            key = Fernet.generate_key()
            self.guard.write_bytes(self.KEY_FILE, key)
            try:
                key_path.chmod(0o600)
            except OSError:
                pass
        else:
            key = key_path.read_bytes().strip()
        return Fernet(key)

    def _read_vault(self) -> dict[str, str]:
        vault_path = self.guard.resolve_inside(self.VAULT_FILE)
        if not vault_path.exists():
            return {}
        raw = vault_path.read_bytes()
        if not raw:
            return {}
        try:
            decrypted = self._get_fernet().decrypt(raw)
            data = json.loads(decrypted.decode("utf-8"))
            return {str(k): str(v) for k, v in data.items()}
        except (InvalidToken, json.JSONDecodeError):
            return {}

    def _write_vault(self, data: dict[str, str]) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        encrypted = self._get_fernet().encrypt(payload)
        self.guard.write_bytes(self.VAULT_FILE, encrypted)
        try:
            self.guard.resolve_inside(self.VAULT_FILE).chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _compose_name(company_id: str, secret_key: str) -> str:
        return f"{company_id}:{secret_key}"

    def set_secret(self, company_id: str, secret_key: str, value: str) -> str:
        composed = self._compose_name(company_id, secret_key)
        clean_val = value.strip()
        if not clean_val:
            self.delete_secret(company_id, secret_key)
            return "deleted"

        if self.use_keyring:
            try:
                import keyring

                keyring.set_password(self.SERVICE_NAME, composed, clean_val)
                self.guard.audit("SECRET_SET", f"Saved secret '{secret_key}' for '{company_id}' in OS keyring")
                return "keyring"
            except Exception:
                pass

        vault = self._read_vault()
        vault[composed] = clean_val
        self._write_vault(vault)
        self.guard.audit("SECRET_SET", f"Saved secret '{secret_key}' for '{company_id}' in workspace encrypted vault")
        return "workspace_vault"

    def get_secret(self, company_id: str, secret_key: str) -> str | None:
        composed = self._compose_name(company_id, secret_key)
        if self.use_keyring:
            try:
                import keyring

                val = keyring.get_password(self.SERVICE_NAME, composed)
                if val:
                    return val
            except Exception:
                pass
        return self._read_vault().get(composed)

    def delete_secret(self, company_id: str, secret_key: str) -> None:
        composed = self._compose_name(company_id, secret_key)
        if self.use_keyring:
            try:
                import keyring

                keyring.delete_password(self.SERVICE_NAME, composed)
            except Exception:
                pass
        vault = self._read_vault()
        if composed in vault:
            del vault[composed]
            self._write_vault(vault)

    def mask_secret(self, value: str | None) -> str:
        if not value:
            return ""
        if len(value) <= 8:
            return "****"
        return f"{value[:4]}...{value[-4:]}"

    def list_secret_status(self, company_id: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        status: dict[str, dict[str, Any]] = {}
        for k in keys:
            val = self.get_secret(company_id, k)
            status[k] = {
                "configured": bool(val),
                "masked": self.mask_secret(val),
            }
        return status
