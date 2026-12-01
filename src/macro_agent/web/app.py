"""FastAPI local Web GUI & API server strictly jailed inside WORKSPACE_ROOT."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import os
import secrets as py_secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from macro_agent.brain.classifier import PILLAR_LABELS
from macro_agent.brain.synthesizer import BriefSynthesizer
from macro_agent.brain.trainer import CompanyTrainer
from macro_agent.brain.voice_analyzer import load_voice_dna
from macro_agent.connectors.db import StateDB
from macro_agent.connectors.site_detector import detect_website_source
from macro_agent.llm.oauth import OAUTH_PROVIDERS, OAuthFlowManager, parse_google_oauth_client_json
from macro_agent.llm.providers import SUPPORTED_PROVIDERS, LLMClient, validate_api_key_format
from macro_agent.llm.secrets import SecretStore
from macro_agent.notify.channels import EventHub
from macro_agent.notify.dispatcher import NotificationDispatcher
from macro_agent.profiles.manager import ProfileManager
from macro_agent.profiles.schema import CompanyProfile, slugify_company_name
from macro_agent.renderer.builder import WordRenderer
from macro_agent.scanner.scheduler import AutoScannerDaemon, ScanCoordinator
from macro_agent.security.bootstrap import (
    WorkspaceRuntime,
    init_workspace,
    is_onboarding_completed,
    mark_onboarding_completed,
)
from macro_agent.security.sandbox import SecurityBoundaryError, validate_public_url

def _resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_static = Path(sys._MEIPASS) / "macro_agent" / "web" / "static"
        if frozen_static.exists():
            return frozen_static
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


class CreateProfileReq(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=120)
    sector: str = Field(default="Finans & Kurumsal Strateji")
    brand_color: str = Field(default="#1B365D")
    secondary_color: str = Field(default="#2B6CB0")
    language: str = Field(default="tr")


class UpdateProfileReq(BaseModel):
    display_name: str | None = None
    sector: str | None = None
    brand_color: str | None = None
    secondary_color: str | None = None
    language: str | None = None
    notification_mode: str | None = None
    scan_interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None
    enabled_pillars: list[str] | None = None
    custom_instructions: str | None = None
    archived: bool | None = None


class ArchiveProfileReq(BaseModel):
    archived: bool = True


class SiteDetectReq(BaseModel):
    url: str
    link_pattern: str = ""


class AddSiteReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str
    watcher_type: str = Field(default="custom_html")
    feed_url: str = ""
    link_pattern: str = ""
    interval_minutes: int = Field(default=60, ge=5, le=10080)


class UpdateSiteReq(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    link_pattern: str | None = None


class GlossaryUpsertReq(BaseModel):
    pillar: str = "custom_company_terms"
    source_term: str
    target_tr: str


class LLMSettingsReq(BaseModel):
    provider: str = "offline"
    model: str = ""
    base_url: str = ""
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    api_key: str | None = None
    clear_api_key: bool = False


class LLMActivateReq(BaseModel):
    provider: str
    model: str | None = None
    base_url: str | None = None


class OAuthStartReq(BaseModel):
    provider: str
    client_id: str = ""
    client_secret: str = ""


class OAuthManualCodeReq(BaseModel):
    state: str = ""
    code_or_url: str


class OAuthDisconnectReq(BaseModel):
    provider: str


class OnboardingLockWorkspaceReq(BaseModel):
    workspace_root: str = ""


class NotificationSettingsReq(BaseModel):
    in_app: bool = True
    desktop: bool = False
    email_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str | None = None
    clear_smtp_password: bool = False
    email_to: str = ""
    webhook_enabled: bool = False
    webhook_url: str | None = None
    clear_webhook_url: bool = False
    telegram_enabled: bool = False
    telegram_chat_id: str = ""
    telegram_bot_token: str | None = None
    clear_telegram_bot_token: bool = False


class DaemonControlReq(BaseModel):
    action: str  # "start" or "stop"
    interval_minutes: int = Field(default=60, ge=5, le=10080)


class SecurityPinReq(BaseModel):
    pin: str = ""


def _hash_pin(pin: str, salt: bytes | None = None) -> dict[str, str]:
    use_salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), use_salt, 120000).hex()
    return {"salt": use_salt.hex(), "hash": digest}


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise SecurityBoundaryError(f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes).")
        chunks.append(chunk)
    return b"".join(chunks)


def _pick_folder_native_os() -> str | None:
    """Open a local OS folder selection dialog via tkinter if display is available."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        selected = filedialog.askdirectory(
            title="Güvenli Çalışma Klasörünü Seçin / Select Locked Secure Folder"
        )
        root.destroy()
        return str(selected).strip() if selected else None
    except Exception:
        return None


class _AppServices:
    """Holds workspace-scoped singletons; supports one-time initial workspace lock before onboarding completes."""

    def __init__(self, runtime: WorkspaceRuntime, *, hub: EventHub | None = None) -> None:
        self.hub = hub or EventHub()
        self.daemon: AutoScannerDaemon | None = None
        self.bind_runtime(runtime)
        self.onboarding_completed = is_onboarding_completed(runtime.workspace_root)

    def bind_runtime(self, runtime: WorkspaceRuntime) -> None:
        if self.daemon is not None:
            self.daemon.stop()
        self.runtime = runtime
        self.guard = runtime.guard
        self.db = StateDB(self.guard)
        self.pm = ProfileManager(self.guard)
        self.pm.ensure_default_profile()
        self.secrets = SecretStore(self.guard, use_keyring=False)
        self.notifier = NotificationDispatcher(self.db, self.secrets, self.hub)
        self.trainer = CompanyTrainer(self.guard, self.pm)
        self.renderer = WordRenderer(self.guard, self.pm)
        self.renderer.ensure_bundled_template()
        self.synthesizer = BriefSynthesizer(
            guard=self.guard,
            db=self.db,
            profile_manager=self.pm,
            trainer=self.trainer,
            secrets=self.secrets,
            renderer=self.renderer,
        )
        self.coordinator = ScanCoordinator(
            db=self.db,
            profile_manager=self.pm,
            notifier=self.notifier,
            synthesizer=self.synthesizer,
        )
        self.daemon = AutoScannerDaemon(self.coordinator, self.pm)
        self.oauth = OAuthFlowManager(self.secrets, self.db)

    def finalize_initial_workspace(self, requested_path: str) -> WorkspaceRuntime:
        if self.onboarding_completed:
            self.guard.audit(
                "WORKSPACE_CHANGE_ATTEMPT",
                f"Blocked post-onboarding workspace change attempt to {requested_path}",
                status="BLOCK",
            )
            raise SecurityBoundaryError("WORKSPACE_ROOT kilitlendi ve çalışma anında değiştirilemez.")

        clean_req = requested_path.strip()
        if clean_req:
            target = Path(clean_req).expanduser().resolve(strict=False)
            if target != self.runtime.workspace_root:
                write_ptr = not bool(os.environ.get("PYTEST_CURRENT_TEST"))
                new_rt = init_workspace(target, write_pointer_in_project=write_ptr, onboarding_completed=True)
                self.bind_runtime(new_rt)
                self.onboarding_completed = True
                return self.runtime

        mark_onboarding_completed(self.runtime)
        self.onboarding_completed = True
        return self.runtime


def create_app(runtime: WorkspaceRuntime, *, start_daemon: bool = False) -> FastAPI:
    svc = _AppServices(runtime)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_daemon and svc.daemon is not None:
            active_prof = svc.pm.ensure_default_profile()
            svc.daemon.start(interval_minutes=active_prof.scan_interval_minutes)
        try:
            yield
        finally:
            if svc.daemon is not None:
                svc.daemon.stop()

    app = FastAPI(title="Macro Report Agent", version="0.1.0", lifespan=lifespan)
    session_secret = py_secrets.token_bytes(32)
    session_cookie_name = "macro_agent_session"

    def _sign_session(pin_hash: str) -> str:
        return hmac.new(session_secret, pin_hash.encode("utf-8"), hashlib.sha256).hexdigest()

    def _verify_pin_value(pin_value: str, pin_cfg: dict[str, Any]) -> bool:
        salt = bytes.fromhex(pin_cfg["salt"])
        check = _hash_pin(pin_value, salt=salt)["hash"]
        return hmac.compare_digest(check, pin_cfg["hash"])

    def _check_pin(
        request: Request,
        x_access_pin: str | None = Header(default=None),
    ) -> None:
        pin_cfg = svc.db.get_setting("_global", "gui_pin")
        if not pin_cfg or not pin_cfg.get("hash"):
            return
        if x_access_pin:
            if _verify_pin_value(x_access_pin, pin_cfg):
                return
            svc.guard.audit("GUI_PIN_FAIL", "Invalid X-Access-Pin submitted", status="BLOCK")
            raise HTTPException(status_code=401, detail="Geçersiz GUI PIN kodu.")
        cookie_tok = request.cookies.get(session_cookie_name)
        expected_tok = _sign_session(pin_cfg["hash"])
        if cookie_tok and hmac.compare_digest(cookie_tok, expected_tok):
            return
        raise HTTPException(status_code=401, detail="GUI PIN gerekli.")

    @app.exception_handler(SecurityBoundaryError)
    async def _sec_err_handler(_req: Request, exc: SecurityBoundaryError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(ValidationError)
    async def _pydantic_err_handler(_req: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": exc.errors()})

    @app.exception_handler(ValueError)
    async def _value_err_handler(_req: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(FileNotFoundError)
    async def _not_found_handler(_req: Request, exc: FileNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        pin_cfg = svc.db.get_setting("_global", "gui_pin")
        pin_enabled = bool(pin_cfg and pin_cfg.get("hash"))
        payload: dict[str, Any] = {
            "ok": True,
            "pin_enabled": pin_enabled,
            "onboarding_completed": svc.onboarding_completed,
            "version": "0.1.0",
        }
        if not pin_enabled:
            payload["workspace_root"] = str(svc.runtime.workspace_root)
        return payload

    # ── First-Run Onboarding (Folder Lock Question + OAuth Entry) ────────────
    @app.get("/api/onboarding/status", dependencies=[Depends(_check_pin)])
    def onboarding_status() -> dict[str, Any]:
        return {
            "onboarding_completed": svc.onboarding_completed,
            "workspace_root": str(svc.runtime.workspace_root),
            "workspace_locked": svc.onboarding_completed,
            "oauth_providers": OAUTH_PROVIDERS,
        }

    @app.post("/api/onboarding/pick-folder", dependencies=[Depends(_check_pin)])
    def onboarding_pick_folder() -> dict[str, Any]:
        if svc.onboarding_completed:
            svc.guard.audit("WORKSPACE_CHANGE_ATTEMPT", "Blocked folder picker after workspace lock", status="BLOCK")
            raise SecurityBoundaryError("WORKSPACE_ROOT zaten kilitlendi ve değiştirilemez.")
        picked = _pick_folder_native_os()
        if not picked:
            return {
                "ok": False,
                "path": str(svc.runtime.workspace_root),
                "detail": "Grafik klasör penceresi açılamadı veya iptal edildi; yolu elle yazabilirsiniz.",
            }
        return {"ok": True, "path": picked}

    @app.post("/api/onboarding/lock-workspace", dependencies=[Depends(_check_pin)])
    def onboarding_lock_workspace(req: OnboardingLockWorkspaceReq) -> dict[str, Any]:
        new_rt = svc.finalize_initial_workspace(req.workspace_root)
        active_id = svc.pm.get_active_company_id()
        return {
            "ok": True,
            "onboarding_completed": True,
            "workspace_locked": True,
            "workspace_root": str(new_rt.workspace_root),
            "active_company_id": active_id,
        }

    def _canonical_oauth_redirect_uri(request: Request) -> str:
        parsed = urlparse(str(request.base_url).rstrip("/"))
        port_part = f":{parsed.port}" if parsed.port else ""
        # Always normalize localhost -> 127.0.0.1 per Google Desktop App loopback requirements
        host = "127.0.0.1" if (parsed.hostname or "").lower() in {"localhost", "127.0.0.1", "0.0.0.0"} else (parsed.hostname or "127.0.0.1")
        return f"{parsed.scheme or 'http'}://{host}{port_part}/api/oauth/callback"

    # ── OAuth 2.0 PKCE Endpoints (OpenAI & Google Gemini) ────────────────────
    @app.get("/api/oauth/{company_id}/status", dependencies=[Depends(_check_pin)])
    def oauth_status(company_id: str, request: Request) -> dict[str, Any]:
        return {
            "providers": OAUTH_PROVIDERS,
            "connections": svc.oauth.status_summary(company_id),
            "redirect_uri": _canonical_oauth_redirect_uri(request),
        }

    @app.post("/api/oauth/{company_id}/import-google-json", dependencies=[Depends(_check_pin)])
    async def oauth_import_google_json(
        company_id: str,
        request: Request,
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        CompanyProfile.validate_slug(company_id)
        data = await _read_upload_bounded(file, 2 * 1024 * 1024)
        redirect_uri = _canonical_oauth_redirect_uri(request)
        parsed = parse_google_oauth_client_json(data, expected_redirect_uri=redirect_uri)
        svc.oauth.save_gemini_client_credentials(
            company_id, parsed.get("client_id", ""), parsed.get("client_secret", "")
        )
        return parsed

    @app.post("/api/oauth/{company_id}/start", dependencies=[Depends(_check_pin)])
    def oauth_start(company_id: str, req: OAuthStartReq, request: Request) -> dict[str, Any]:
        redirect_uri = _canonical_oauth_redirect_uri(request)
        started = svc.oauth.start_flow(
            company_id=company_id,
            provider=req.provider.strip(),
            redirect_uri=redirect_uri,
            client_id=req.client_id,
            client_secret=req.client_secret,
        )
        return {**started, "redirect_uri": redirect_uri}

    @app.get("/api/oauth/callback", response_class=HTMLResponse)
    def oauth_callback(
        request: Request,
        code: str = Query(default=""),
        state: str = Query(default=""),
        error: str = Query(default=""),
        error_description: str = Query(default=""),
        client_id: str = Query(default=""),
    ) -> HTMLResponse:
        if error:
            safe_err = html.escape(error)
            safe_desc = html.escape(error_description)
            is_invalid_client = (
                error.strip().lower() == "invalid_client" or "generic_3p" in error_description.lower()
            )
            help_html = (
                "<p style='color:#475569;font-size:13px;'><b>OpenAI OAuth (<code>invalid_client</code> / <code>generic_3p</code>):</b> "
                "OpenAI veya ChatGPT hesap/organizasyon politikası bu istemciyi engelliyor olabilir. "
                "Onaylı bir <code>oaiapp_...</code> İstemci ID'niz varsa AI Kurulumu ekranındaki <b>Opsiyonel OpenAI Client ID</b> "
                "alanına girin; yoksa sağlayıcı olarak <b>OpenAI (ChatGPT API Key)</b> seçip <code>sk-...</code> anahtarınızı kullanın. "
                "(Google Gemini OAuth kullanıyorsanız Client ID'nizin aktif bir <b>Desktop app</b> kimliği olduğundan emin olun.)</p>"
                if is_invalid_client
                else "<p style='color:#475569;font-size:13px;'>Google Cloud Console'da <b>Test users</b> listesine Gmail "
                "adresinizi eklediğinizden ve istemci tipinin <b>Desktop app</b> (veya Web app ise redirect URI'nin "
                "<code>http://127.0.0.1:8765/api/oauth/callback</code>) olduğundan emin olun.</p>"
            )
            return HTMLResponse(
                f"<html><body style='font-family:sans-serif;padding:24px;'>"
                f"<h2>OAuth Girişi İptal Edildi veya Engellendi</h2>"
                f"<p><strong>{safe_err}</strong> {safe_desc}</p>"
                f"{help_html}"
                f"<script>if(window.opener){{window.opener.postMessage({{type:'macro_oauth_error',error:{json.dumps(error)}}},'*');}}</script>"
                f"</body></html>",
                status_code=400,
            )
        try:
            q_map = dict(request.query_params)
            resolved_client_id = client_id.strip() or str(
                q_map.get("issued_client_id")
                or q_map.get("dynamic_client_id")
                or q_map.get("app_id")
                or q_map.get("registered_client_id")
                or ""
            ).strip()
            if not resolved_client_id:
                for qk, qv in q_map.items():
                    if qk in {"code", "state", "error", "error_description"}:
                        continue
                    if str(qv).strip().startswith(("oaiapp_", "app_")):
                        resolved_client_id = str(qv).strip()
                        break
            svc.guard.audit(
                "OAUTH_CALLBACK_RX",
                f"Callback keys={sorted(q_map.keys())} client_prefix={(resolved_client_id[:10] if resolved_client_id else 'none')}",
            )
            res = svc.oauth.exchange_callback(state=state, code=code, issued_client_id=resolved_client_id)
            payload_js = json.dumps({"type": "macro_oauth_done", **res}, ensure_ascii=False)
            email = html.escape(res.get("account_email") or res.get("provider") or "OAuth")
            return HTMLResponse(
                f"<html><body style='font-family:sans-serif;padding:28px;text-align:center;'>"
                f"<h2 style='color:#047857;'>Güvenli OAuth Girişi Tamamlandı</h2>"
                f"<p>Bağlı hesap: <strong>{email}</strong></p>"
                f"<p>Bu pencere otomatik kapanmazsa kapatıp ana uygulamaya dönebilirsiniz.</p>"
                f"<script>if(window.opener){{window.opener.postMessage({payload_js},'*');setTimeout(()=>window.close(),700);}}</script>"
                f"</body></html>"
            )
        except Exception as exc:
            err_text = str(exc)
            safe_msg = html.escape(err_text)
            return HTMLResponse(
                f"<html><body style='font-family:sans-serif;padding:24px;'>"
                f"<h2 style='color:#b91c1c;'>OAuth Doğrulama Hatası</h2><p>{safe_msg}</p>"
                f"<p style='color:#475569;font-size:13px;'>İpucu: OpenAI OAuth bu hesapta token vermiyorsa "
                f"<b>OpenAI (ChatGPT API Key)</b> ile <code>sk-...</code> anahtarı; Google Gemini için "
                f"<b>Google Gemini (API Key)</b> veya Desktop app <code>client_secret_*.json</code> kullanabilirsiniz.</p>"
                f"<script>if(window.opener){{window.opener.postMessage({{type:'macro_oauth_error',error:{json.dumps(err_text, ensure_ascii=False)}}},'*');}}</script>"
                f"</body></html>",
                status_code=400,
            )

    @app.post("/api/oauth/{company_id}/exchange", dependencies=[Depends(_check_pin)])
    def oauth_manual_exchange(company_id: str, req: OAuthManualCodeReq) -> dict[str, Any]:
        CompanyProfile.validate_slug(company_id)
        raw = req.code_or_url.strip()
        code = raw
        state = req.state.strip()
        issued_cid = ""
        if raw.startswith(("http://", "https://")) or ("code=" in raw):
            parsed = urlparse(raw if "://" in raw else f"http://127.0.0.1/?{raw.lstrip('?')}")
            qs = parse_qs(parsed.query)
            code = (qs.get("code") or [""])[0]
            state = state or (qs.get("state") or [""])[0]
            issued_cid = (
                (qs.get("client_id") or qs.get("issued_client_id") or qs.get("dynamic_client_id") or [""])[0]
            ).strip()
        if not code or not state:
            raise HTTPException(status_code=400, detail="OAuth 'code' ve 'state' bilgisi eksik.")
        return svc.oauth.exchange_callback(state=state, code=code, issued_client_id=issued_cid)

    @app.post("/api/oauth/{company_id}/disconnect", dependencies=[Depends(_check_pin)])
    def oauth_disconnect(company_id: str, req: OAuthDisconnectReq) -> dict[str, Any]:
        svc.oauth.disconnect(company_id, req.provider)
        return {"ok": True, "connections": svc.oauth.status_summary(company_id)}

    # ── Security & Locked Workspace Endpoints ────────────────────────────────
    @app.get("/api/security/status", dependencies=[Depends(_check_pin)])
    def security_status() -> dict[str, Any]:
        pin_cfg = svc.db.get_setting("_global", "gui_pin")
        return {
            "workspace_root": str(svc.runtime.workspace_root),
            "workspace_locked": svc.onboarding_completed,
            "onboarding_completed": svc.onboarding_completed,
            "pin_enabled": bool(pin_cfg and pin_cfg.get("hash")),
            "audit_log_tail": svc.guard.read_audit_log(tail=80),
        }

    @app.post("/api/security/unlock")
    def unlock_security_session(req: SecurityPinReq, response: Response) -> dict[str, Any]:
        pin_cfg = svc.db.get_setting("_global", "gui_pin")
        if not pin_cfg or not pin_cfg.get("hash"):
            return {"unlocked": True, "pin_enabled": False}
        if not req.pin or not _verify_pin_value(req.pin, pin_cfg):
            svc.guard.audit("GUI_PIN_FAIL", "Invalid PIN in /api/security/unlock", status="BLOCK")
            raise HTTPException(status_code=401, detail="Geçersiz GUI PIN kodu.")
        response.set_cookie(
            key=session_cookie_name,
            value=_sign_session(pin_cfg["hash"]),
            httponly=True,
            samesite="strict",
            path="/",
        )
        return {"unlocked": True, "pin_enabled": True}

    @app.api_route(
        "/api/security/workspace",
        methods=["POST", "PUT", "PATCH", "DELETE"],
        dependencies=[Depends(_check_pin)],
    )
    async def reject_workspace_mutation(request: Request) -> JSONResponse:
        body_bytes = await request.body()
        svc.runtime.assert_locked_root_unchanged(body_bytes.decode("utf-8", errors="replace")[:120] or "mutation")
        return JSONResponse(status_code=403, content={"detail": "WORKSPACE_ROOT is locked."})

    @app.post("/api/security/pin", dependencies=[Depends(_check_pin)])
    def set_security_pin(req: SecurityPinReq, response: Response) -> dict[str, Any]:
        clean = req.pin.strip()
        response.delete_cookie(key=session_cookie_name, path="/")
        if not clean:
            svc.db.set_setting("_global", "gui_pin", {})
            svc.guard.audit("GUI_PIN_CLEAR", "Cleared optional GUI PIN protection")
            return {"pin_enabled": False}
        pin_cfg = _hash_pin(clean)
        svc.db.set_setting("_global", "gui_pin", pin_cfg)
        svc.guard.audit("GUI_PIN_SET", "Updated optional GUI PIN protection")
        return {"pin_enabled": True}

    # ── Company Profile Endpoints ─────────────────────────────────────────────
    @app.get("/api/profiles", dependencies=[Depends(_check_pin)])
    def list_profiles(include_archived: bool = False) -> dict[str, Any]:
        active_id = svc.pm.get_active_company_id()
        profiles = [p.model_dump() for p in svc.pm.list_profiles(include_archived=include_archived)]
        return {"active_company_id": active_id, "profiles": profiles}

    @app.post("/api/profiles", dependencies=[Depends(_check_pin)])
    def create_profile(req: CreateProfileReq) -> dict[str, Any]:
        try:
            prof = svc.pm.create_profile(
                display_name=req.display_name,
                sector=req.sector,
                brand_color=req.brand_color,
                secondary_color=req.secondary_color,
                language=req.language,
            )
            svc.pm.set_active_company_id(prof.company_id)
            svc.db.seed_builtin_sites(prof.company_id)
            return {"profile": prof.model_dump(), "active_company_id": prof.company_id}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/profiles/{company_id}/activate", dependencies=[Depends(_check_pin)])
    def activate_profile(company_id: str) -> dict[str, Any]:
        try:
            prof = svc.pm.set_active_company_id(company_id)
            svc.db.seed_builtin_sites(prof.company_id)
            return {"active_company_id": prof.company_id, "profile": prof.model_dump()}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.patch("/api/profiles/{company_id}", dependencies=[Depends(_check_pin)])
    def update_profile(company_id: str, req: UpdateProfileReq) -> dict[str, Any]:
        prof = svc.pm.get_profile(company_id)
        data = prof.model_dump()
        for k, v in req.model_dump(exclude_none=True).items():
            data[k] = v
        updated = svc.pm.save_profile(CompanyProfile(**data))
        return {"profile": updated.model_dump()}

    @app.post("/api/profiles/{company_id}/clone", dependencies=[Depends(_check_pin)])
    def clone_profile(company_id: str, req: CreateProfileReq) -> dict[str, Any]:
        cloned = svc.pm.clone_profile(company_id, req.display_name)
        svc.db.seed_builtin_sites(cloned.company_id)
        return {"profile": cloned.model_dump()}

    @app.post("/api/profiles/{company_id}/archive", dependencies=[Depends(_check_pin)])
    def archive_profile(company_id: str, req: ArchiveProfileReq) -> dict[str, Any]:
        updated = svc.pm.archive_profile(company_id, archived=req.archived)
        active_id = svc.pm.get_active_company_id()
        if req.archived and active_id == updated.company_id:
            remaining = svc.pm.list_profiles(include_archived=False)
            if remaining:
                active_id = svc.pm.set_active_company_id(remaining[0].company_id).company_id
        return {"profile": updated.model_dump(), "active_company_id": active_id}

    @app.get("/api/profiles/{company_id}/export", dependencies=[Depends(_check_pin)])
    def export_profile_pack(company_id: str) -> FileResponse:
        pack_path = svc.pm.export_company_pack(company_id)
        return FileResponse(path=str(pack_path), filename=pack_path.name, media_type="application/zip")

    @app.post("/api/profiles/import", dependencies=[Depends(_check_pin)])
    async def import_profile_pack(
        file: UploadFile = File(...),
        target_company_id: str | None = Form(default=None),
        overwrite: bool = Form(default=False),
    ) -> dict[str, Any]:
        data = await _read_upload_bounded(file, 100 * 1024 * 1024)
        prof = svc.pm.import_company_pack(data, target_company_id=target_company_id or None, overwrite=overwrite)
        svc.db.seed_builtin_sites(prof.company_id)
        svc.pm.set_active_company_id(prof.company_id)
        return {"profile": prof.model_dump()}

    # ── Company Voice & Document Training Endpoints ──────────────────────────
    @app.get("/api/training/{company_id}", dependencies=[Depends(_check_pin)])
    def get_training_state(company_id: str) -> dict[str, Any]:
        prof = svc.pm.get_profile(company_id)
        docs = svc.pm.list_training_documents(prof.company_id)
        voice_dna = load_voice_dna(svc.guard, prof.company_id, language=prof.language)
        glossary = svc.trainer.load_glossary(prof.company_id)
        learned_edits = svc.trainer.load_learned_edits(prof.company_id)
        logo_p = svc.pm.get_logo_path(prof.company_id)
        return {
            "documents": docs,
            "voice_dna": voice_dna,
            "glossary": glossary,
            "learned_edits": learned_edits,
            "has_logo": logo_p is not None and logo_p.exists(),
            "logo_source": ("manual" if logo_p.name.startswith("logo.") else "extracted") if logo_p else "",
        }

    @app.post("/api/training/{company_id}/upload", dependencies=[Depends(_check_pin)])
    async def upload_training_doc(company_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        data = await _read_upload_bounded(file, 50 * 1024 * 1024)
        saved = svc.pm.save_training_document(company_id, file.filename or "document.txt", data)
        train_res = svc.trainer.train_company_brain(company_id)
        return {"saved_filename": saved.name, **train_res}

    @app.post("/api/training/{company_id}/retrain", dependencies=[Depends(_check_pin)])
    def retrain_company(company_id: str) -> dict[str, Any]:
        return svc.trainer.train_company_brain(company_id)

    @app.delete("/api/training/{company_id}/documents/{filename}", dependencies=[Depends(_check_pin)])
    def delete_training_doc(company_id: str, filename: str) -> dict[str, Any]:
        svc.pm.delete_training_document(company_id, filename)
        train_res = svc.trainer.train_company_brain(company_id)
        return {"deleted": filename, **train_res}

    @app.post("/api/training/{company_id}/glossary", dependencies=[Depends(_check_pin)])
    def add_glossary_term(company_id: str, req: GlossaryUpsertReq) -> dict[str, Any]:
        glossary = svc.trainer.upsert_glossary_term(company_id, req.pillar, req.source_term, req.target_tr)
        return {"glossary": glossary}

    @app.post("/api/training/{company_id}/learn-from-edit", dependencies=[Depends(_check_pin)])
    async def learn_from_edit(
        company_id: str,
        original_rel_path: str = Form(...),
        edited_file: UploadFile = File(...),
    ) -> dict[str, Any]:
        data = await _read_upload_bounded(edited_file, 30 * 1024 * 1024)
        return svc.trainer.learn_from_edited_docx(company_id, original_rel_path, data)

    # ── Websites, Dynamic Onboarding & Scanner Endpoints ──────────────────────
    @app.get("/api/sites/{company_id}", dependencies=[Depends(_check_pin)])
    def list_sites(company_id: str) -> dict[str, Any]:
        return {"sites": svc.db.list_watched_sites(company_id), "pillars": PILLAR_LABELS}

    @app.post("/api/sites/{company_id}/detect", dependencies=[Depends(_check_pin)])
    def preview_new_site(company_id: str, req: SiteDetectReq) -> dict[str, Any]:
        CompanyProfile.validate_slug(company_id)
        try:
            return detect_website_source(req.url, custom_link_pattern=req.link_pattern)
        except SecurityBoundaryError:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Site taranamadı: {exc}")

    @app.post("/api/sites/{company_id}", dependencies=[Depends(_check_pin)])
    def add_custom_site(company_id: str, req: AddSiteReq) -> dict[str, Any]:
        safe_url = validate_public_url(req.url)
        safe_feed = validate_public_url(req.feed_url) if req.feed_url.strip() else ""
        key = f"custom-{slugify_company_name(req.name)}-{hashlib.sha1(safe_url.encode()).hexdigest()[:6]}"
        site = svc.db.upsert_watched_site(
            company_id,
            site_key=key,
            name=req.name.strip(),
            url=safe_url,
            watcher_type=req.watcher_type,
            feed_url=safe_feed,
            link_pattern=req.link_pattern.strip(),
            interval_minutes=req.interval_minutes,
            enabled=True,
            is_builtin=False,
        )
        return {"site": site}

    @app.patch("/api/sites/{company_id}/{site_id}", dependencies=[Depends(_check_pin)])
    def patch_site(company_id: str, site_id: int, req: UpdateSiteReq) -> dict[str, Any]:
        updated = svc.db.update_site_settings(
            company_id,
            site_id,
            enabled=req.enabled,
            interval_minutes=req.interval_minutes,
            name=req.name,
            link_pattern=req.link_pattern,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Site bulunamadı.")
        return {"site": updated}

    @app.delete("/api/sites/{company_id}/{site_id}", dependencies=[Depends(_check_pin)])
    def remove_custom_site(company_id: str, site_id: int) -> dict[str, Any]:
        deleted = svc.db.delete_custom_site(company_id, site_id)
        if not deleted:
            raise HTTPException(status_code=400, detail="Yalnızca kullanıcı tarafından eklenen siteler silinebilir.")
        return {"deleted": True}

    @app.post("/api/scan/{company_id}/run", dependencies=[Depends(_check_pin)])
    def run_scan_now(
        company_id: str,
        site_id: int | None = Query(default=None),
        limit_per_site: int = Query(default=15, ge=1, le=50),
    ) -> dict[str, Any]:
        return svc.coordinator.scan_company_now(company_id, site_id=site_id, limit_per_site=limit_per_site)

    @app.get("/api/scan/{company_id}/history", dependencies=[Depends(_check_pin)])
    def scan_history(company_id: str) -> dict[str, Any]:
        assert svc.daemon is not None
        return {"runs": svc.db.list_scan_runs(company_id), "daemon": svc.daemon.status()}

    @app.post("/api/scan/daemon", dependencies=[Depends(_check_pin)])
    def control_daemon(req: DaemonControlReq) -> dict[str, Any]:
        assert svc.daemon is not None
        if req.action == "start":
            svc.daemon.start(interval_minutes=req.interval_minutes)
        elif req.action == "stop":
            svc.daemon.stop()
        return {"daemon": svc.daemon.status()}

    # ── Discovered Items & 1-Click Word Brief Generation ─────────────────────
    @app.get("/api/items/{company_id}", dependencies=[Depends(_check_pin)])
    def list_items(
        company_id: str,
        only_financial: bool = True,
        limit: int = 80,
        include_dismissed: bool = False,
    ) -> dict[str, Any]:
        return {
            "items": svc.db.list_discovered_items(
                company_id,
                limit=limit,
                only_financial=only_financial,
                exclude_dismissed=not include_dismissed,
            )
        }

    @app.post("/api/items/{company_id}/{item_id}/generate", dependencies=[Depends(_check_pin)])
    def generate_report_from_item(company_id: str, item_id: int) -> dict[str, Any]:
        try:
            return svc.synthesizer.generate_for_item(company_id, item_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Rapor üretim hatası: {exc}")

    @app.post("/api/items/{company_id}/{item_id}/dismiss", dependencies=[Depends(_check_pin)])
    def dismiss_item(company_id: str, item_id: int) -> dict[str, Any]:
        svc.db.update_item_status(company_id, item_id, "dismissed")
        return {"ok": True}

    # ── Notifications & Live SSE Stream ──────────────────────────────────────
    @app.get("/api/notifications/{company_id}", dependencies=[Depends(_check_pin)])
    def list_notifications(company_id: str) -> dict[str, Any]:
        return {
            "notifications": svc.db.list_notifications(company_id, limit=60),
            "config": svc.notifier.get_channel_config(company_id),
            "secret_status": svc.secrets.list_secret_status(
                company_id, ["notify_webhook_url", "notify_telegram_token", "notify_smtp_password"]
            ),
        }

    @app.post("/api/notifications/{company_id}/read-all", dependencies=[Depends(_check_pin)])
    def mark_all_read(company_id: str) -> dict[str, Any]:
        svc.db.mark_notifications_read(company_id)
        return {"ok": True}

    @app.post("/api/notifications/{company_id}/config", dependencies=[Depends(_check_pin)])
    def save_notification_config(company_id: str, req: NotificationSettingsReq) -> dict[str, Any]:
        company_id = CompanyProfile.validate_slug(company_id)
        if req.clear_webhook_url:
            svc.secrets.delete_secret(company_id, "notify_webhook_url")
        elif req.webhook_url and req.webhook_url.strip():
            validate_public_url(req.webhook_url.strip())
            svc.secrets.set_secret(company_id, "notify_webhook_url", req.webhook_url.strip())

        if req.clear_telegram_bot_token:
            svc.secrets.delete_secret(company_id, "notify_telegram_token")
        elif req.telegram_bot_token and req.telegram_bot_token.strip():
            svc.secrets.set_secret(company_id, "notify_telegram_token", req.telegram_bot_token.strip())

        if req.clear_smtp_password:
            svc.secrets.delete_secret(company_id, "notify_smtp_password")
        elif req.smtp_password and req.smtp_password.strip():
            svc.secrets.set_secret(company_id, "notify_smtp_password", req.smtp_password.strip())

        svc.db.set_setting(
            company_id,
            "notify_channels",
            {
                "in_app": req.in_app,
                "desktop": req.desktop,
                "email_enabled": req.email_enabled,
                "smtp_host": req.smtp_host,
                "smtp_port": req.smtp_port,
                "smtp_user": req.smtp_user,
                "email_to": req.email_to,
                "webhook_enabled": req.webhook_enabled,
                "telegram_enabled": req.telegram_enabled,
                "telegram_chat_id": req.telegram_chat_id,
            },
        )
        return {"ok": True, "config": svc.notifier.get_channel_config(company_id)}

    @app.post("/api/notifications/{company_id}/test", dependencies=[Depends(_check_pin)])
    def test_notifications(company_id: str) -> dict[str, Any]:
        prof = svc.pm.get_profile(company_id)
        results = svc.notifier.notify_item(
            profile=prof,
            title="Test Bildirimi — Finansal Takip Ajanı",
            message=f"{prof.display_name} profili için bildirim kanalları test edildi.",
            url="http://127.0.0.1:8765",
            respect_quiet_hours=False,
        )
        return {"results": results}

    @app.get("/api/events", dependencies=[Depends(_check_pin)])
    async def sse_events(request: Request):
        loop = asyncio.get_running_loop()
        queue = svc.hub.subscribe(loop)

        async def event_stream():
            try:
                yield f"data: {json.dumps({'type': 'connected'})}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                svc.hub.unsubscribe(queue)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    # ── Reports & Branding Endpoints ─────────────────────────────────────────
    # NOTE: /api/reports/download MUST be registered before /api/reports/{company_id}
    @app.get("/api/reports/download", dependencies=[Depends(_check_pin)])
    def download_report(
        rel_path: str = Query(...),
        company_id: str | None = Query(default=None),
    ) -> FileResponse:
        cid = CompanyProfile.validate_slug(company_id or svc.pm.get_active_company_id())
        output_dir = svc.guard.resolve_inside(f"profiles/{cid}/output")
        target = svc.guard.resolve_inside(rel_path)
        if not target.is_relative_to(output_dir) or target.suffix.lower() != ".docx":
            svc.guard.audit(
                "DOWNLOAD_SCOPE_BLOCK",
                f"Blocked out-of-scope download request for '{cid}': {rel_path}",
                status="BLOCK",
            )
            raise SecurityBoundaryError("İndirme yalnızca aktif şirketin output/*.docx dosyaları ile sınırlıdır.")
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Rapor dosyası bulunamadı.")
        return FileResponse(
            path=str(target),
            filename=target.name,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    @app.get("/api/reports/{company_id}", dependencies=[Depends(_check_pin)])
    def list_reports(company_id: str) -> dict[str, Any]:
        cid = CompanyProfile.validate_slug(company_id)
        return {
            "db_reports": svc.db.list_reports(cid),
            "files": svc.pm.list_output_reports(cid),
        }

    @app.post("/api/branding/{company_id}/template", dependencies=[Depends(_check_pin)])
    async def upload_company_template(company_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        data = await _read_upload_bounded(file, 25 * 1024 * 1024)
        saved = svc.pm.save_company_template(company_id, file.filename or "company_template.docx", data)
        return {"saved": saved.name}

    @app.post("/api/branding/{company_id}/logo", dependencies=[Depends(_check_pin)])
    async def upload_company_logo(company_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
        data = await _read_upload_bounded(file, 15 * 1024 * 1024)
        saved = svc.pm.save_company_logo(company_id, file.filename or "logo.png", data)
        return {"saved": saved.name}

    @app.get("/api/branding/{company_id}/logo", dependencies=[Depends(_check_pin)])
    def get_company_logo(company_id: str) -> FileResponse:
        cid = CompanyProfile.validate_slug(company_id)
        svc.pm.get_profile(cid)
        logo_path = svc.pm.get_logo_path(cid)
        if logo_path is None or not logo_path.exists():
            raise HTTPException(status_code=404, detail="Şirket logosu bulunamadı.")
        ext = logo_path.suffix.lower()
        media = "image/jpeg" if ext in {".jpg", ".jpeg"} else "image/png"
        return FileResponse(path=str(logo_path), filename=logo_path.name, media_type=media)

    # ── BYOK LLM Configuration Endpoints ─────────────────────────────────────
    @app.get("/api/llm/{company_id}", dependencies=[Depends(_check_pin)])
    def get_llm_settings(company_id: str) -> dict[str, Any]:
        company_id = CompanyProfile.validate_slug(company_id)
        cfg = svc.db.get_setting(company_id, "llm_config", {"provider": "offline"}) or {"provider": "offline"}
        prefs = svc.db.get_setting(company_id, "llm_provider_prefs", {}) or {}
        if not isinstance(prefs, dict):
            prefs = {}
        provider = str(cfg.get("provider") or "offline").lower().strip()
        key_status = svc.secrets.list_secret_status(
            company_id,
            ["llm_api_key_gemini", "llm_api_key_openai", "llm_api_key_anthropic", "llm_api_key_azure"],
        )
        oauth_connections = svc.oauth.status_summary(company_id)
        if provider in {"openai_oauth", "gemini_oauth"}:
            has_auth = bool(oauth_connections.get(provider, {}).get("connected"))
        else:
            has_auth = bool(
                provider in {"offline", "ollama"}
                or svc.secrets.get_secret(company_id, f"llm_api_key_{provider}")
                or svc.secrets.get_secret(company_id, "llm_api_key")
            )

        providers_status: list[dict[str, Any]] = []
        for prov_key, meta in SUPPORTED_PROVIDERS.items():
            pref_entry = prefs.get(prov_key) if isinstance(prefs.get(prov_key), dict) else {}
            saved_model = str(pref_entry.get("model") or "")
            saved_base_url = str(pref_entry.get("base_url") or "")
            if prov_key == provider:
                if not saved_model and cfg.get("model"):
                    saved_model = str(cfg.get("model") or "")
                if not saved_base_url and cfg.get("base_url"):
                    saved_base_url = str(cfg.get("base_url") or "")

            if prov_key in {"openai_oauth", "gemini_oauth"}:
                auth_method = "oauth"
                prov_has_auth = bool(oauth_connections.get(prov_key, {}).get("connected"))
            elif prov_key == "offline":
                auth_method = "offline"
                prov_has_auth = True
            elif prov_key == "ollama":
                auth_method = "local"
                prov_has_auth = True
            else:
                auth_method = "api_key"
                prov_has_auth = bool(svc.secrets.get_secret(company_id, f"llm_api_key_{prov_key}"))

            providers_status.append(
                {
                    "provider": prov_key,
                    "label": meta["label"],
                    "default_model": meta["default_model"],
                    "saved_model": saved_model,
                    "saved_base_url": saved_base_url,
                    "has_auth": prov_has_auth,
                    "auth_method": auth_method,
                    "active": prov_key == provider,
                }
            )

        return {
            "config": cfg,
            "supported_providers": SUPPORTED_PROVIDERS,
            "key_status": key_status,
            "oauth_connections": oauth_connections,
            "active_provider_has_key": has_auth,
            "providers_status": providers_status,
        }

    @app.post("/api/llm/{company_id}", dependencies=[Depends(_check_pin)])
    def save_llm_settings(company_id: str, req: LLMSettingsReq) -> dict[str, Any]:
        company_id = CompanyProfile.validate_slug(company_id)
        provider = req.provider.lower().strip()
        if provider not in SUPPORTED_PROVIDERS:
            raise HTTPException(status_code=400, detail=f"Desteklenmeyen sağlayıcı: {provider}")
        if req.base_url.strip() and provider != "offline":
            validate_public_url(req.base_url.strip(), allow_local_llm=(provider == "ollama"))

        clean_model = req.model.strip()
        clean_base_url = req.base_url.strip()

        prefs = svc.db.get_setting(company_id, "llm_provider_prefs", {}) or {}
        if not isinstance(prefs, dict):
            prefs = {}
        prefs[provider] = {"model": clean_model, "base_url": clean_base_url}
        svc.db.set_setting(company_id, "llm_provider_prefs", prefs)

        svc.db.set_setting(
            company_id,
            "llm_config",
            {
                "provider": provider,
                "model": clean_model,
                "base_url": clean_base_url,
                "temperature": req.temperature,
            },
        )
        if req.clear_api_key:
            svc.secrets.delete_secret(company_id, f"llm_api_key_{provider}")
        elif req.api_key and req.api_key.strip():
            try:
                clean_key = validate_api_key_format(req.api_key)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            svc.secrets.set_secret(company_id, f"llm_api_key_{provider}", clean_key)
        return get_llm_settings(company_id)

    @app.post("/api/llm/{company_id}/activate", dependencies=[Depends(_check_pin)])
    def activate_llm_provider(company_id: str, req: LLMActivateReq) -> dict[str, Any]:
        company_id = CompanyProfile.validate_slug(company_id)
        provider = req.provider.lower().strip()
        if provider not in SUPPORTED_PROVIDERS:
            raise HTTPException(status_code=400, detail=f"Desteklenmeyen sağlayıcı: {provider}")

        cur_cfg = svc.db.get_setting(company_id, "llm_config", {}) or {}
        temperature = float(cur_cfg.get("temperature", 0.2))
        prefs = svc.db.get_setting(company_id, "llm_provider_prefs", {}) or {}
        if not isinstance(prefs, dict):
            prefs = {}
        prov_pref = prefs.get(provider) if isinstance(prefs.get(provider), dict) else {}

        model = req.model.strip() if req.model is not None else str(prov_pref.get("model") or "")
        base_url = req.base_url.strip() if req.base_url is not None else str(prov_pref.get("base_url") or "")

        if base_url and provider != "offline":
            validate_public_url(base_url, allow_local_llm=(provider == "ollama"))

        prefs[provider] = {"model": model, "base_url": base_url}
        svc.db.set_setting(company_id, "llm_provider_prefs", prefs)
        svc.db.set_setting(
            company_id,
            "llm_config",
            {
                "provider": provider,
                "model": model,
                "base_url": base_url,
                "temperature": temperature,
            },
        )
        return get_llm_settings(company_id)

    @app.delete("/api/secrets/{company_id}/{secret_key}", dependencies=[Depends(_check_pin)])
    def delete_company_secret(company_id: str, secret_key: str) -> dict[str, Any]:
        cid = CompanyProfile.validate_slug(company_id)
        allowed_keys = {
            "llm_api_key_gemini",
            "llm_api_key_openai",
            "llm_api_key_openai_oauth",
            "llm_api_key_gemini_oauth",
            "llm_api_key_anthropic",
            "llm_api_key_azure",
            "llm_api_key",
            "notify_webhook_url",
            "notify_telegram_token",
            "notify_smtp_password",
        }
        if secret_key not in allowed_keys:
            raise HTTPException(status_code=400, detail="Bilinmeyen gizli anahtar adı.")
        svc.secrets.delete_secret(cid, secret_key)
        svc.guard.audit("SECRET_DELETE", f"Deleted secret '{secret_key}' for '{cid}'")
        return {"deleted": secret_key}

    @app.post("/api/llm/{company_id}/test", dependencies=[Depends(_check_pin)])
    def test_llm_connection(company_id: str) -> dict[str, Any]:
        cfg = svc.synthesizer.get_llm_config(company_id)
        try:
            return LLMClient(cfg).test_connection()
        except Exception as exc:
            return {"ok": False, "provider": cfg.provider, "model": cfg.resolved_model(), "message": str(exc)}

    # ── Static Frontend ──────────────────────────────────────────────────────
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def serve_index() -> HTMLResponse:
        idx = STATIC_DIR / "index.html"
        if not idx.exists():
            return HTMLResponse("<h1>Macro Report Agent Web GUI missing static/index.html</h1>")
        return HTMLResponse(idx.read_text(encoding="utf-8"))

    return app
