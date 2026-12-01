"""Standard RFC 7636 OAuth 2.0 Authorization Code + PKCE (S256) flow for OpenAI & Google Gemini."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from macro_agent.connectors.db import StateDB
from macro_agent.llm.secrets import SecretStore
from macro_agent.profiles.schema import CompanyProfile

OAUTH_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai_oauth": {
        "label": "OpenAI (ChatGPT / Codex OAuth 2.0 PKCE)",
        "auth_url": "https://auth.openai.com/api/accounts/authorize",
        "token_url": "https://auth.openai.com/api/accounts/oauth/token",
        "default_client_id": "dynamic_agent_client",
        "scopes": "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
        "resource": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
    },
    "gemini_oauth": {
        "label": "Google Gemini (Google Cloud OAuth 2.0 PKCE)",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "default_client_id": "",
        "scopes": "openid email https://www.googleapis.com/auth/generative-language",
        "resource": "",
        "default_model": "gemini-3.8-flash",
    },
}


def parse_google_oauth_client_json(raw_bytes: bytes, expected_redirect_uri: str = "") -> dict[str, Any]:
    """Parse a Google Cloud Console `client_secret_*.json` download cleanly."""
    payload = json.loads(raw_bytes.decode("utf-8"))
    if "installed" in payload and isinstance(payload["installed"], dict):
        client_type = "installed"
        section = payload["installed"]
    elif "web" in payload and isinstance(payload["web"], dict):
        client_type = "web"
        section = payload["web"]
    else:
        raise ValueError("Geçersiz Google OAuth JSON dosyası ('installed' veya 'web' bölümü bulunamadı).")

    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    redirect_uris = [str(u).strip() for u in (section.get("redirect_uris") or [])]
    if not client_id:
        raise ValueError("JSON dosyasında client_id alanı bulunamadı.")

    warning = ""
    if client_type == "web" and expected_redirect_uri and expected_redirect_uri not in redirect_uris:
        warning = (
            f"Bu JSON 'Web application' türünde ve '{expected_redirect_uri}' adresi redirect_uris listesinde yok. "
            "Google Cloud Console -> Credentials -> Authorized redirect URIs bölümüne bu adresi ekleyin veya "
            "'Desktop app' türünde OAuth istemcisi oluşturun."
        )
    return {
        "client_type": client_type,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uris": redirect_uris,
        "warning": warning,
    }


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 `code_verifier` and S256 `code_challenge`."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _decode_jwt_email(id_token: str) -> str:
    try:
        parts = id_token.split(".")
        if len(parts) < 2:
            return ""
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8"))
        return str(claims.get("email") or claims.get("preferred_username") or "")
    except Exception:
        return ""


@dataclass
class PendingOAuthSession:
    state: str
    provider: str
    company_id: str
    client_id: str
    client_secret: str
    code_verifier: str
    redirect_uri: str
    created_at: float


class OAuthFlowManager:
    """Manages OAuth 2.0 PKCE sessions and encrypted token refresh inside WORKSPACE_ROOT."""

    SESSION_TTL_SECONDS = 900.0

    def __init__(self, secrets_store: SecretStore, db: StateDB) -> None:
        self.secrets = secrets_store
        self.db = db
        self._pending: dict[str, PendingOAuthSession] = {}

    def _cleanup_expired(self) -> None:
        now = time.time()
        expired = [k for k, v in self._pending.items() if now - v.created_at > self.SESSION_TTL_SECONDS]
        for k in expired:
            del self._pending[k]

    def _get_or_create_openai_host_id(self) -> str:
        """Return a stable installation UUID URN required by OpenAI SIWC dynamic clients."""
        existing = str(self.db.get_setting("_global", "openai_oauth_host_id", "") or "").strip()
        if existing:
            return existing
        host_id = f"urn:uuid:{uuid.uuid4()}"
        self.db.set_setting("_global", "openai_oauth_host_id", host_id)
        return host_id

    def start_flow(
        self,
        *,
        company_id: str,
        provider: str,
        redirect_uri: str,
        client_id: str = "",
        client_secret: str = "",
    ) -> dict[str, str]:
        cid = CompanyProfile.validate_slug(company_id)
        if provider not in OAUTH_PROVIDERS:
            raise ValueError(f"Desteklenmeyen OAuth sağlayıcısı: {provider}")

        spec = OAUTH_PROVIDERS[provider]
        explicit_client_id = client_id.strip()
        if provider == "openai_oauth" and explicit_client_id.startswith("sk-"):
            raise ValueError(
                "Geçersiz OpenAI OAuth Client ID: 'sk-...' bir API anahtarıdır, OAuth Client ID değildir. "
                "API anahtarınız varsa sağlayıcı olarak 'OpenAI (ChatGPT API Key)' seçin."
            )
        reused_client_id = (
            str(self.db.get_setting("_global", "openai_issued_client_id", "") or "").strip()
            if provider == "openai_oauth"
            else ""
        )
        effective_client_id = explicit_client_id or reused_client_id or str(spec["default_client_id"])
        if not effective_client_id:
            raise ValueError(
                "Google Gemini OAuth için Google Cloud Console'dan alınan Masaüstü Uygulaması Client ID gereklidir."
            )
        if provider == "gemini_oauth" and ".apps.googleusercontent.com" not in effective_client_id:
            raise ValueError(
                "Geçersiz Google OAuth Client ID: Değer '.apps.googleusercontent.com' ile bitmelidir "
                "(API Key veya Proje ID değil). API anahtarınız (AIza...) varsa 'Google Gemini (API Key)' seçin."
            )

        self._cleanup_expired()
        verifier, challenge = generate_pkce_pair()
        state = secrets.token_urlsafe(32)

        params: dict[str, str] = {
            "response_type": "code",
            "client_id": effective_client_id,
            "redirect_uri": redirect_uri,
            "scope": spec["scopes"],
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if provider == "openai_oauth":
            params["ext_agent_host_id"] = self._get_or_create_openai_host_id()
            params["nonce"] = secrets.token_urlsafe(24)
            if effective_client_id == str(spec["default_client_id"]):
                params["agent_name_hint"] = "MacroReportAgent"
            if spec["resource"]:
                params["resource"] = spec["resource"]
        elif provider == "gemini_oauth":
            params["access_type"] = "offline"
            params["prompt"] = "consent"

        session = PendingOAuthSession(
            state=state,
            provider=provider,
            company_id=cid,
            client_id=effective_client_id,
            client_secret=client_secret.strip(),
            code_verifier=verifier,
            redirect_uri=redirect_uri,
            created_at=time.time(),
        )
        self._pending[state] = session
        auth_url = f"{spec['auth_url']}?{urlencode(params)}"
        self.secrets.guard.audit("OAUTH_START", f"Started {provider} PKCE flow for '{cid}'")
        return {"state": state, "auth_url": auth_url, "provider": provider}

    def exchange_callback(self, *, state: str, code: str, issued_client_id: str = "") -> dict[str, Any]:
        self._cleanup_expired()
        matched_key: str | None = None
        for key in list(self._pending.keys()):
            if hmac.compare_digest(key, state):
                matched_key = key
                break
        if matched_key is None:
            raise ValueError("Geçersiz veya süresi dolmuş OAuth state parametresi.")

        session = self._pending.pop(matched_key)
        spec = OAUTH_PROVIDERS[session.provider]
        exchange_client_id = issued_client_id.strip() or session.client_id

        form_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code.strip(),
            "redirect_uri": session.redirect_uri,
            "client_id": exchange_client_id,
            "code_verifier": session.code_verifier,
        }
        if session.client_secret:
            form_data["client_secret"] = session.client_secret

        with httpx.Client(timeout=25.0) as client:
            resp = client.post(
                spec["token_url"],
                data=form_data,
                headers={"Accept": "application/json"},
            )
            resp.raise_for_status()
            token_data = resp.json()

        access_token = str(token_data.get("access_token") or "")
        if not access_token:
            raise ValueError("OAuth token yanıtında access_token bulunamadı.")

        expires_in = int(token_data.get("expires_in") or 3600)
        final_client_id = str(token_data.get("client_id") or exchange_client_id)
        if session.provider == "openai_oauth" and final_client_id and final_client_id != str(spec["default_client_id"]):
            self.db.set_setting("_global", "openai_issued_client_id", final_client_id)
        account_email = _decode_jwt_email(str(token_data.get("id_token") or ""))

        stored_payload = {
            "provider": session.provider,
            "client_id": final_client_id,
            "client_secret": session.client_secret,
            "access_token": access_token,
            "refresh_token": str(token_data.get("refresh_token") or ""),
            "token_type": str(token_data.get("token_type") or "Bearer"),
            "expires_at": int(time.time()) + expires_in,
            "account_email": account_email,
        }
        self.secrets.set_secret(
            session.company_id,
            f"oauth_tokens_{session.provider}",
            json.dumps(stored_payload, ensure_ascii=False),
        )

        # Activate this OAuth provider for the company automatically
        cur_cfg = self.db.get_setting(session.company_id, "llm_config", {}) or {}
        self.db.set_setting(
            session.company_id,
            "llm_config",
            {
                "provider": session.provider,
                "model": cur_cfg.get("model") or spec["default_model"],
                "base_url": "",
                "temperature": float(cur_cfg.get("temperature", 0.2)),
            },
        )
        self.secrets.guard.audit(
            "OAUTH_CONNECTED",
            f"Connected {session.provider} OAuth for '{session.company_id}' ({account_email or 'authenticated'})",
        )
        return {
            "ok": True,
            "company_id": session.company_id,
            "provider": session.provider,
            "account_email": account_email,
            "expires_at": stored_payload["expires_at"],
        }

    def get_token_info(self, company_id: str, provider: str) -> dict[str, Any] | None:
        cid = CompanyProfile.validate_slug(company_id)
        raw = self.secrets.get_secret(cid, f"oauth_tokens_{provider}")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    def get_valid_access_token(self, company_id: str, provider: str) -> str | None:
        cid = CompanyProfile.validate_slug(company_id)
        info = self.get_token_info(cid, provider)
        if not info:
            return None
        expires_at = int(info.get("expires_at") or 0)
        if expires_at - int(time.time()) > 60:
            return str(info.get("access_token") or "") or None

        refresh_tok = str(info.get("refresh_token") or "")
        if not refresh_tok or provider not in OAUTH_PROVIDERS:
            return str(info.get("access_token") or "") or None

        # Attempt refresh automatically
        spec = OAUTH_PROVIDERS[provider]
        form_data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_tok,
            "client_id": str(info.get("client_id") or spec["default_client_id"]),
        }
        if info.get("client_secret"):
            form_data["client_secret"] = str(info["client_secret"])
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(spec["token_url"], data=form_data, headers={"Accept": "application/json"})
                resp.raise_for_status()
                refreshed = resp.json()
            new_access = str(refreshed.get("access_token") or "")
            if not new_access:
                return None
            info["access_token"] = new_access
            if refreshed.get("refresh_token"):
                info["refresh_token"] = str(refreshed["refresh_token"])
            info["expires_at"] = int(time.time()) + int(refreshed.get("expires_in") or 3600)
            self.secrets.set_secret(cid, f"oauth_tokens_{provider}", json.dumps(info, ensure_ascii=False))
            return new_access
        except Exception:
            return None

    def status_summary(self, company_id: str) -> dict[str, dict[str, Any]]:
        cid = CompanyProfile.validate_slug(company_id)
        out: dict[str, dict[str, Any]] = {}
        for prov in OAUTH_PROVIDERS:
            info = self.get_token_info(cid, prov)
            out[prov] = {
                "connected": bool(info and info.get("access_token")),
                "account_email": str((info or {}).get("account_email") or ""),
                "expires_at": int((info or {}).get("expires_at") or 0),
                "has_refresh_token": bool((info or {}).get("refresh_token")),
            }
        return out

    def disconnect(self, company_id: str, provider: str) -> None:
        cid = CompanyProfile.validate_slug(company_id)
        self.secrets.delete_secret(cid, f"oauth_tokens_{provider}")
        if provider == "openai_oauth":
            self.db.set_setting("_global", "openai_issued_client_id", "")
        self.secrets.guard.audit("OAUTH_DISCONNECT", f"Disconnected {provider} OAuth for '{cid}'")
