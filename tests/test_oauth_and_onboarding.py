"""Tests for OAuth 2.0 PKCE flow and first-run secure-folder onboarding lock."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

import macro_agent.llm.oauth as oauth_mod
import macro_agent.llm.providers as prov_mod
from macro_agent.llm.providers import LLMClient, LLMConfig
from macro_agent.security.bootstrap import init_workspace
from macro_agent.web.app import create_app


class _DummyResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


def test_first_run_onboarding_locks_workspace_permanently(tmp_path: Path) -> None:
    staging_ws = tmp_path / "staging_ws"
    chosen_ws = tmp_path / "user_chosen_secure_ws"
    rt = init_workspace(staging_ws, write_pointer_in_project=False, onboarding_completed=False)
    app = create_app(rt, start_daemon=False)

    with TestClient(app) as client:
        st1 = client.get("/api/onboarding/status").json()
        assert st1["onboarding_completed"] is False
        assert st1["workspace_locked"] is False

        # One-time lock onto the user's chosen secure folder
        locked = client.post(
            "/api/onboarding/lock-workspace",
            json={"workspace_root": str(chosen_ws)},
        )
        assert locked.status_code == 200
        body = locked.json()
        assert body["onboarding_completed"] is True
        assert body["workspace_locked"] is True
        assert body["workspace_root"] == str(chosen_ws.resolve())
        assert (chosen_ws / "data" / "state.db").exists()

        # Any subsequent attempt to change WORKSPACE_ROOT MUST be blocked with 403
        again = client.post(
            "/api/onboarding/lock-workspace",
            json={"workspace_root": str(tmp_path / "evil_ws")},
        )
        assert again.status_code == 403
        assert client.post("/api/onboarding/pick-folder").status_code == 403
        assert client.post("/api/security/workspace", json={"workspace_root": "/tmp/evil"}).status_code == 403


def test_oauth_pkce_flow_refresh_and_llm_bearer(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "oauth_ws"
    rt = init_workspace(ws, write_pointer_in_project=False, onboarding_completed=True)
    app = create_app(rt, start_daemon=False)

    token_calls: list[dict] = []

    class FakeHttpClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, data=None, headers=None, json=None):
            if "oauth/token" in url or "oauth2.googleapis.com/token" in url:
                token_calls.append({"url": url, "data": dict(data or {})})
                grant = (data or {}).get("grant_type")
                if grant == "refresh_token":
                    return _DummyResponse({"access_token": "tok_refreshed_456", "expires_in": 3600})
                return _DummyResponse(
                    {
                        "access_token": "tok_initial_123",
                        "refresh_token": "rtok_xyz",
                        "expires_in": 3600,
                        "client_id": "oaiapp_test123",
                    }
                )
            # Mock OpenAI/Gemini LLM API call verifying Bearer header
            token_calls.append({"url": url, "headers": dict(headers or {}), "json": json})
            if "generativelanguage.googleapis.com" in url:
                return _DummyResponse({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
            return _DummyResponse({"choices": [{"message": {"content": "OK"}}]})

    monkeypatch.setattr(oauth_mod.httpx, "Client", FakeHttpClient)
    monkeypatch.setattr(prov_mod.httpx, "Client", FakeHttpClient)

    with TestClient(app) as client:
        cid = client.get("/api/profiles").json()["active_company_id"]

        # Start OpenAI PKCE flow
        started = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"})
        assert started.status_code == 200
        start_data = started.json()
        assert "code_challenge=" in start_data["auth_url"]
        assert "code_challenge_method=S256" in start_data["auth_url"]

        # Invalid CSRF state is rejected
        bad_cb = client.get("/api/oauth/callback", params={"state": "wrong_state", "code": "abc"})
        assert bad_cb.status_code == 400

        # Valid callback exchanges code_verifier for tokens cleanly
        ok_cb = client.get("/api/oauth/callback", params={"state": start_data["state"], "code": "auth_code_99"})
        assert ok_cb.status_code == 200
        assert "macro_oauth_done" in ok_cb.text

        # OAuth status & LLM config now active with Bearer token
        llm_state = client.get(f"/api/llm/{cid}").json()
        assert llm_state["config"]["provider"] == "openai_oauth"
        assert llm_state["oauth_connections"]["openai_oauth"]["connected"] is True
        assert llm_state["active_provider_has_key"] is True

        # LLM test connection uses Bearer tok_initial_123
        test_res = client.post(f"/api/llm/{cid}/test").json()
        assert test_res["ok"] is True
        assert token_calls[-1]["headers"]["Authorization"] == "Bearer tok_initial_123"

        # Test Gemini OAuth Bearer path cleanly
        g_res = LLMClient(LLMConfig(provider="gemini_oauth", api_key="gem_oauth_tok")).test_connection()
        assert g_res["ok"] is True
        assert token_calls[-1]["headers"]["Authorization"] == "Bearer gem_oauth_tok"

        # Disconnect clears OAuth state
        disc = client.post(f"/api/oauth/{cid}/disconnect", json={"provider": "openai_oauth"}).json()
        assert disc["connections"]["openai_oauth"]["connected"] is False

        # Dynamic client_id returned on callback replaces 'dynamic_agent_client' in token exchange
        dyn_start = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        dyn_cb = client.get(
            "/api/oauth/callback",
            params={"state": dyn_start["state"], "code": "dyn_code", "client_id": "oaiapp_issued_777"},
        )
        assert dyn_cb.status_code == 200
        tok_req = [c for c in token_calls if "oauth/token" in c.get("url", "")][-1]
        assert tok_req["data"]["client_id"] == "oaiapp_issued_777"

        # Invalid Google client_id rejected upfront instead of hitting Google Access Blocked screen
        bad_gem = client.post(
            f"/api/oauth/{cid}/start",
            json={"provider": "gemini_oauth", "client_id": "not-a-valid-google-client"},
        )
        assert bad_gem.status_code == 400

        # Valid Google Desktop Client ID uses least-privilege generative-language scope & 127.0.0.1 canonical URI
        good_gem = client.post(
            f"/api/oauth/{cid}/start",
            json={"provider": "gemini_oauth", "client_id": "12345.apps.googleusercontent.com"},
            headers={"host": "localhost:8765"},
        )
        assert good_gem.status_code == 200
        auth_url = good_gem.json()["auth_url"]
        assert "generative-language" in auth_url
        assert "cloud-platform" not in auth_url
        assert "127.0.0.1" in good_gem.json()["redirect_uri"]

        # Google OAuth JSON import checks 'installed' vs 'web'
        installed_json = json.dumps(
            {"installed": {"client_id": "999.apps.googleusercontent.com", "client_secret": "sec_123"}}
        ).encode("utf-8")
        imp_ok = client.post(
            f"/api/oauth/{cid}/import-google-json",
            files={"file": ("client_secret.json", installed_json, "application/json")},
        )
        assert imp_ok.status_code == 200
        assert imp_ok.json()["client_type"] == "installed"
        assert imp_ok.json()["warning"] == ""

        web_json = json.dumps(
            {
                "web": {
                    "client_id": "888.apps.googleusercontent.com",
                    "client_secret": "sec_web",
                    "redirect_uris": ["https://example.com/other"],
                }
            }
        ).encode("utf-8")
        imp_warn = client.post(
            f"/api/oauth/{cid}/import-google-json",
            files={"file": ("client_web.json", web_json, "application/json")},
        )
        assert imp_warn.status_code == 200
        assert "redirect_uris" in imp_warn.json()["warning"]


def test_openai_siwc_parameters_reuse_and_responses_fallback(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "openai_siwc_ws"
    rt = init_workspace(ws, write_pointer_in_project=False, onboarding_completed=True)
    app = create_app(rt, start_daemon=False)

    calls: list[dict] = []

    class FakeSiwcHttpClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, data=None, headers=None, json=None):
            calls.append({"url": url, "data": dict(data or {}), "json": json})
            if "oauth/token" in url:
                return _DummyResponse(
                    {
                        "access_token": "siwc_tok_abc",
                        "refresh_token": "siwc_ref_xyz",
                        "expires_in": 3600,
                        "client_id": "oaiapp_persisted_900",
                    }
                )
            if url.endswith("/chat/completions"):
                return _DummyResponse({"error": "scope restricted"}, status_code=403)
            if url.endswith("/responses"):
                return _DummyResponse({"output_text": "Responses API OK"})
            raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(oauth_mod.httpx, "Client", FakeSiwcHttpClient)
    monkeypatch.setattr(prov_mod.httpx, "Client", FakeSiwcHttpClient)

    with TestClient(app) as client:
        cid = client.get("/api/profiles").json()["active_company_id"]

        # Reject sk- API keys entered as OpenAI OAuth Client ID upfront
        bad_sk = client.post(
            f"/api/oauth/{cid}/start",
            json={"provider": "openai_oauth", "client_id": "sk-proj-secret123"},
        )
        assert bad_sk.status_code == 400
        assert "OpenAI (ChatGPT API Key)" in bad_sk.json()["detail"]

        # Initial OpenAI SIWC start sends host_id, nonce, SIWC scopes, and agent_name_hint
        start1 = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        url1 = start1["auth_url"]
        assert "client_id=dynamic_agent_client" in url1
        assert "ext_agent_host_id=urn%3Auuid%3A" in url1
        assert "nonce=" in url1
        assert "chatgpt.tokens.use.direct" in url1
        assert "agent_name_hint=MacroReportAgent" in url1

        cb1 = client.get("/api/oauth/callback", params={"state": start1["state"], "code": "code1"})
        assert cb1.status_code == 200

        # Subsequent flow reuses issued oaiapp_persisted_900 and omits agent_name_hint
        start2 = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        url2 = start2["auth_url"]
        assert "client_id=oaiapp_persisted_900" in url2
        assert "agent_name_hint=" not in url2

        # Disconnect clears persisted oaiapp_ client_id cleanly
        client.post(f"/api/oauth/{cid}/disconnect", json={"provider": "openai_oauth"})
        start3 = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        assert "client_id=dynamic_agent_client" in start3["auth_url"]

        # Callback invalid_client renders targeted generic_3p / API Key guidance
        err_cb = client.get(
            "/api/oauth/callback",
            params={"error": "invalid_client", "error_description": "product: generic_3p"},
        )
        assert err_cb.status_code == 400
        assert "oaiapp_" in err_cb.text
        assert "OpenAI (ChatGPT API Key)" in err_cb.text

    # OpenAI OAuth /v1/chat/completions 403 falls back cleanly to /v1/responses
    res = LLMClient(LLMConfig(provider="openai_oauth", api_key="siwc_tok_abc")).complete_text(
        "sys", "hello"
    )
    assert res == "Responses API OK"
    assert any(c["url"].endswith("/responses") for c in calls)
    tok_post = next(c for c in calls if "oauth/token" in c["url"])
    assert tok_post["data"].get("resource") == "https://api.openai.com/v1"


def test_openai_token_error_message_and_gemini_client_persistence(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "oauth_persist_ws"
    rt = init_workspace(ws, write_pointer_in_project=False, onboarding_completed=True)
    app = create_app(rt, start_daemon=False)

    token_requests: list[dict] = []

    class FakeErrAndRefreshClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, data=None, headers=None, json=None):
            payload = dict(data or {})
            token_requests.append({"url": url, "data": payload, "headers": dict(headers or {})})
            if payload.get("client_id") == "dynamic_agent_client":
                return _DummyResponse({"error": "invalid_client"}, status_code=400)
            if payload.get("client_id") == "oaiapp_retry_888":
                return _DummyResponse(
                    {"error": "invalid_grant", "error_description": "Code already used"}, status_code=400
                )
            if payload.get("grant_type") == "refresh_token":
                return _DummyResponse({"access_token": "refreshed_tok", "expires_in": 3600})
            if "chat/completions" in url:
                return _DummyResponse({"choices": [{"message": {"content": "OK"}}]})
            return _DummyResponse(
                {"access_token": "tok_alt_ok", "refresh_token": "rtok_alt", "expires_in": 10}
            )

    monkeypatch.setattr(oauth_mod.httpx, "Client", FakeErrAndRefreshClient)
    monkeypatch.setattr(prov_mod.httpx, "Client", FakeErrAndRefreshClient)

    with TestClient(app) as client:
        cid = client.get("/api/profiles").json()["active_company_id"]

        # Callback receiving alternate query param dynamic_client_id=oaiapp_alt_555 succeeds and passes resource
        st_alt = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        cb_alt = client.get(
            "/api/oauth/callback",
            params={"state": st_alt["state"], "code": "c_alt", "dynamic_client_id": "oaiapp_alt_555"},
        )
        assert cb_alt.status_code == 200
        assert token_requests[-1]["data"]["client_id"] == "oaiapp_alt_555"
        assert token_requests[-1]["data"]["resource"] == "https://api.openai.com/v1"

        # Verify refresh_token also forwards resource=https://api.openai.com/v1 (expires_in=10 triggers auto-refresh)
        test_call = client.post(f"/api/llm/{cid}/test")
        assert test_call.status_code == 200
        refresh_req = [r for r in token_requests if r["data"].get("grant_type") == "refresh_token"][-1]
        assert refresh_req["data"]["resource"] == "https://api.openai.com/v1"
        assert token_requests[-1]["headers"]["Authorization"] == "Bearer refreshed_tok"

        # When OpenAI returns 400 invalid_client at /oauth/token, surface actionable message & postMessage
        client.post(f"/api/oauth/{cid}/disconnect", json={"provider": "openai_oauth"})
        st_fail = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        cb_fail = client.get("/api/oauth/callback", params={"state": st_fail["state"], "code": "app_code_not_client"})
        assert cb_fail.status_code == 400
        assert "invalid_client" in cb_fail.text
        assert "macro_oauth_error" in cb_fail.text
        assert "OpenAI (ChatGPT API Key)" in cb_fail.text

        # When OpenAI returns invalid_grant with an issued client_id, retain issued client_id for retry
        st_retry1 = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        cb_retry1 = client.get(
            "/api/oauth/callback",
            params={"state": st_retry1["state"], "code": "c_ig", "client_id": "oaiapp_retry_888"},
        )
        assert cb_retry1.status_code == 400
        assert "invalid_grant" in cb_retry1.text
        st_retry2 = client.post(f"/api/oauth/{cid}/start", json={"provider": "openai_oauth"}).json()
        assert "client_id=oaiapp_retry_888" in st_retry2["auth_url"]

        # Importing Google OAuth JSON persists Desktop Client ID & Secret for subsequent 1-click starts
        google_json = json.dumps(
            {"installed": {"client_id": "777.apps.googleusercontent.com", "client_secret": "g_sec_777"}}
        ).encode("utf-8")
        imp = client.post(
            f"/api/oauth/{cid}/import-google-json",
            files={"file": ("client_secret_777.json", google_json, "application/json")},
        )
        assert imp.status_code == 200

        llm_st = client.get(f"/api/llm/{cid}").json()
        assert llm_st["oauth_connections"]["gemini_oauth"]["configured_client_id"] == "777.apps.googleusercontent.com"
        assert llm_st["oauth_connections"]["gemini_oauth"]["has_client_secret"] is True

        # Starting gemini_oauth without repeating client_id/client_secret reuses persisted credentials
        gem_start = client.post(f"/api/oauth/{cid}/start", json={"provider": "gemini_oauth"})
        assert gem_start.status_code == 200
        assert "777.apps.googleusercontent.com" in gem_start.json()["auth_url"]

        # Non-ASCII pasted text (e.g. Turkish 'İpucu...') is rejected upfront instead of crashing HTTP Bearer headers
        bad_key_resp = client.post(
            f"/api/llm/{cid}",
            json={"provider": "openai", "api_key": "İpucu: yanlış metin"},
        )
        assert bad_key_resp.status_code == 400
        assert "ASCII" in bad_key_resp.json()["detail"]

        # Deleting oauth key slot works cleanly too
        del_oauth_key = client.delete(f"/api/secrets/{cid}/llm_api_key_openai_oauth")
        assert del_oauth_key.status_code == 200

    # Even if an old vault stored non-ASCII text, LLMClient raises readable ValueError instead of UnicodeEncodeError
    try:
        LLMClient(LLMConfig(provider="openai", api_key="İpucu...")).complete_text("sys", "hi")
        raise AssertionError("Expected ValueError for non-ASCII API key")
    except ValueError as exc:
        assert "Geçersiz API anahtarı biçimi" in str(exc)


def test_openai_429_rate_limit_cascade_and_insufficient_quota(monkeypatch) -> None:
    attempted_models: list[str] = []
    slept: list[float] = []
    monkeypatch.setattr(prov_mod.time, "sleep", lambda s: slept.append(s))

    class FakeRateLimitClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, headers=None, json=None):
            m = (json or {}).get("model", "")
            attempted_models.append(m)
            if m == "gpt-4.1-nano" and attempted_models.count("gpt-4.1-nano") >= 2:
                return _DummyResponse({"choices": [{"message": {"content": "OK_OPENAI_FAILOVER"}}]})
            return _DummyResponse(
                {"error": {"message": "Rate limit reached", "type": "requests", "code": "rate_limit_exceeded"}},
                status_code=429,
            )

    monkeypatch.setattr(prov_mod.httpx, "Client", FakeRateLimitClient)
    out = LLMClient(LLMConfig(provider="openai", model="gpt-4.1-mini", api_key="sk-test-123")).complete_text(
        "sys", "hi"
    )
    assert out == "OK_OPENAI_FAILOVER"
    assert "gpt-4o-mini" in attempted_models
    assert slept == [1.5]

    quota_calls: list[str] = []

    class FakeQuotaClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, headers=None, json=None):
            quota_calls.append((json or {}).get("model", ""))
            return _DummyResponse(
                {
                    "error": {
                        "message": "You exceeded your current quota, please check your plan and billing details.",
                        "type": "insufficient_quota",
                        "code": "insufficient_quota",
                    }
                },
                status_code=429,
            )

    monkeypatch.setattr(prov_mod.httpx, "Client", FakeQuotaClient)
    try:
        LLMClient(LLMConfig(provider="openai", api_key="sk-test-123")).complete_text("sys", "hi")
        raise AssertionError("Expected ValueError for insufficient_quota")
    except ValueError as exc:
        msg = str(exc)
        assert "insufficient_quota" in msg
        assert "ChatGPT Plus" in msg
        assert "Google Gemini" in msg
    assert len(quota_calls) == 1
