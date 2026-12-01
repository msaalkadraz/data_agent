"""Unified BYOK LLM client supporting Gemini, OpenAI, Anthropic, Azure/OpenAI-compatible, Ollama, and Offline mode."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel

from macro_agent.security.sandbox import validate_public_url

SUPPORTED_PROVIDERS: dict[str, dict[str, str]] = {
    "openai_oauth": {
        "label": "OpenAI (OAuth 2.0 Güvenli Tarayıcı Girişi)",
        "default_model": "gpt-4.1-mini",
        "default_base_url": "https://api.openai.com/v1",
    },
    "gemini_oauth": {
        "label": "Google Gemini (OAuth 2.0 Güvenli Tarayıcı Girişi)",
        "default_model": "gemini-3.8-flash",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
    },
    "gemini": {
        "label": "Google Gemini (API Key)",
        "default_model": "gemini-3.8-flash",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
    },
    "openai": {
        "label": "OpenAI (ChatGPT API Key)",
        "default_model": "gpt-4.1-mini",
        "default_base_url": "https://api.openai.com/v1",
    },
    "anthropic": {
        "label": "Anthropic Claude (API Key)",
        "default_model": "claude-3-7-sonnet-latest",
        "default_base_url": "https://api.anthropic.com/v1",
    },
    "azure": {
        "label": "Azure / OpenAI-Compatible Endpoint",
        "default_model": "gpt-4o-mini",
        "default_base_url": "https://api.openai.com/v1",
    },
    "ollama": {
        "label": "Local Ollama (100% Offline)",
        "default_model": "qwen2.5:14b",
        "default_base_url": "http://127.0.0.1:11434",
    },
    "offline": {
        "label": "Offline Kurumsal Önizleme (API Anahtarı Gerektirmez)",
        "default_model": "deterministic-tr-v1",
        "default_base_url": "",
    },
}


@dataclass
class LLMConfig:
    provider: str = "offline"
    model: str = ""
    api_key: str | None = None
    base_url: str = ""
    temperature: float = 0.2
    timeout_seconds: float = 120.0

    def resolved_model(self) -> str:
        if self.model.strip():
            return self.model.strip()
        return SUPPORTED_PROVIDERS.get(self.provider, {}).get("default_model", "deterministic-tr-v1")

    def resolved_base_url(self) -> str:
        raw = self.base_url.strip() or SUPPORTED_PROVIDERS.get(self.provider, {}).get("default_base_url", "")
        if raw and self.provider != "offline":
            allow_local = self.provider == "ollama"
            validate_public_url(raw, allow_local_llm=allow_local)
        return raw.rstrip("/")


def validate_api_key_format(raw_key: str | None) -> str:
    """Return trimmed API key after verifying it is safe ASCII without whitespace/control chars."""
    clean = (raw_key or "").strip()
    if not clean:
        return ""
    if not clean.isascii() or any(ch.isspace() or ord(ch) < 32 for ch in clean):
        raise ValueError(
            "Geçersiz API anahtarı biçimi (Türkçe/ASCII dışı karakter veya boşluk içeriyor). "
            "Lütfen yalnızca gerçek API anahtarınızı (ör. OpenAI için 'sk-...', Gemini için 'AIza...') yapıştırın."
        )
    return clean


def _parse_openai_error(resp: httpx.Response) -> tuple[str, str]:
    """Extract (code, message) from an OpenAI-compatible HTTP error response."""
    err_code = ""
    err_msg = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                err_code = str(err.get("code") or err.get("type") or "").strip()
                err_msg = str(err.get("message") or "").strip()
            elif err:
                err_msg = str(err).strip()
    except Exception:
        err_msg = (getattr(resp, "text", "") or "").strip()[:300]
    return err_code, err_msg


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


class LLMClient:
    """Thin pure-httpx BYOK client."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def complete_text(self, system_prompt: str, user_prompt: str) -> str:
        provider = (self.config.provider or "offline").lower().strip()
        model = self.config.resolved_model()

        if provider == "offline":
            raise RuntimeError("Offline provider should be handled via deterministic synthesizer fallback.")

        base_url = self.config.resolved_base_url()
        timeout = httpx.Timeout(self.config.timeout_seconds)
        api_key = validate_api_key_format(self.config.api_key)

        if provider in {"gemini", "gemini_oauth"}:
            if not api_key:
                raise ValueError(
                    "Google Gemini OAuth oturumu bağlı değil."
                    if provider == "gemini_oauth"
                    else "Gemini API anahtarı yapılandırılmamış."
                )
            clean_model = model.removeprefix("models/")
            candidates_to_try = [clean_model]
            for fb in (
                "gemini-3.8-flash",
                "gemini-flash-latest",
                "gemini-3-flash-preview",
                "gemini-3.1-flash-lite",
                "gemini-flash-lite-latest",
            ):
                if fb not in candidates_to_try:
                    candidates_to_try.append(fb)

            headers = {"Content-Type": "application/json"}
            if provider == "gemini_oauth":
                headers["Authorization"] = f"Bearer {api_key}"
            else:
                headers["x-goog-api-key"] = api_key
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": self.config.temperature,
                    "maxOutputTokens": 8192,
                },
            }

            data: dict[str, Any] = {}
            with httpx.Client(timeout=timeout) as client:
                last_exc: Exception | None = None
                retryable_candidates = list(candidates_to_try)
                for attempt in range(2):
                    next_round: list[str] = []
                    for candidate_model in retryable_candidates:
                        url = f"{base_url}/models/{candidate_model}:generateContent"
                        try:
                            resp = client.post(url, headers=headers, json=payload)
                            if resp.status_code == 404:
                                try:
                                    resp.raise_for_status()
                                except Exception as exc:
                                    last_exc = exc
                                continue
                            if resp.status_code in {429, 500, 502, 503, 504}:
                                try:
                                    resp.raise_for_status()
                                except Exception as exc:
                                    last_exc = exc
                                next_round.append(candidate_model)
                                continue
                            resp.raise_for_status()
                            data = resp.json()
                            last_exc = None
                            break
                        except httpx.TimeoutException as exc:
                            last_exc = exc
                            next_round.append(candidate_model)
                            continue
                    if last_exc is None:
                        break
                    if not next_round or attempt == 1:
                        raise last_exc
                    retryable_candidates = next_round
                    time.sleep(1.5)
                if last_exc is not None:
                    raise last_exc

            candidates = data.get("candidates") or []
            parts = (((candidates[0] if candidates else {}).get("content") or {}).get("parts")) or []
            text_parts = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
            if not text_parts:
                text_parts = [p.get("text", "") for p in parts if p.get("text")]
            return "\n".join(text_parts).strip()

        if provider in {"openai", "openai_oauth", "azure"}:
            if not api_key and provider in {"openai", "openai_oauth"}:
                raise ValueError(
                    "OpenAI OAuth oturumu bağlı değil."
                    if provider == "openai_oauth"
                    else "OpenAI API anahtarı yapılandırılmamış."
                )
            parts = urlsplit(base_url)
            clean_path = parts.path.rstrip("/")
            if not clean_path.endswith("/chat/completions"):
                new_path = f"{clean_path}/chat/completions" if clean_path else "/chat/completions"
                url = urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, parts.fragment))
            else:
                url = base_url
            headers = {"Content-Type": "application/json"}
            if api_key:
                if "openai.azure.com" in url:
                    headers["api-key"] = api_key
                else:
                    headers["Authorization"] = f"Bearer {api_key}"
            candidates_to_try = [model]
            if provider in {"openai", "openai_oauth"}:
                for fb in ("gpt-4.1-mini", "gpt-4o-mini", "gpt-4.1-nano"):
                    if fb not in candidates_to_try:
                        candidates_to_try.append(fb)

            def _build_payload(target_model: str) -> dict[str, Any]:
                return {
                    "model": target_model,
                    "temperature": self.config.temperature,
                    "max_tokens": 8192,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }

            data: dict[str, Any] = {}
            with httpx.Client(timeout=timeout) as client:
                last_exc: Exception | None = None
                retryable_candidates = list(candidates_to_try)
                for attempt in range(2):
                    next_round: list[str] = []
                    retry_delay = 1.5
                    for candidate_model in retryable_candidates:
                        resp = client.post(url, headers=headers, json=_build_payload(candidate_model))
                        if resp.status_code < 400:
                            data = resp.json()
                            last_exc = None
                            break
                        if provider == "openai_oauth" and resp.status_code in {400, 403, 404}:
                            # Tokens minted with chatgpt.tokens.use.direct may target /v1/responses
                            resp_path = (
                                f"{clean_path[:-len('/chat/completions')]}/responses"
                                if clean_path.endswith("/chat/completions")
                                else (f"{clean_path}/responses" if clean_path else "/responses")
                            )
                            resp_url = urlunsplit(
                                (parts.scheme, parts.netloc, resp_path, parts.query, parts.fragment)
                            )
                            resp_payload = {
                                "model": candidate_model,
                                "instructions": system_prompt,
                                "input": user_prompt,
                                "temperature": self.config.temperature,
                                "max_output_tokens": 8192,
                            }
                            r_resp = client.post(resp_url, headers=headers, json=resp_payload)
                            if r_resp.status_code < 400:
                                r_data = r_resp.json()
                                output_text = str(r_data.get("output_text") or "").strip()
                                if output_text:
                                    return output_text
                                extracted: list[str] = []
                                for item in r_data.get("output") or []:
                                    for part in item.get("content") or []:
                                        if part.get("text"):
                                            extracted.append(str(part["text"]))
                                return "\n".join(extracted).strip()
                            r_resp.raise_for_status()

                        err_code, err_msg = _parse_openai_error(resp)
                        if err_code == "insufficient_quota" or "exceeded your current quota" in err_msg.lower():
                            raise ValueError(
                                f"OpenAI API kotası yetersiz (429 insufficient_quota): {err_msg or 'API kredisi/bakiyesi yok'}. "
                                "Not: ChatGPT Plus aboneliği OpenAI API bakiyesi içermez — "
                                "platform.openai.com/settings/organization/billing üzerinden kredi yükleyin veya "
                                "Abonelik (BYOK) sekmesinden Google Gemini (API Key) sağlayıcısına geçin."
                            )
                        if resp.status_code == 404 and provider in {"openai", "openai_oauth"}:
                            last_exc = ValueError(
                                f"OpenAI model bulunamadı ({candidate_model}): {err_msg or 'HTTP 404'}"
                            )
                            continue
                        if resp.status_code in {429, 500, 502, 503, 504}:
                            raw_ra = (getattr(resp, "headers", None) or {}).get("retry-after")
                            if raw_ra:
                                try:
                                    retry_delay = min(max(float(raw_ra), 0.5), 5.0)
                                except Exception:
                                    pass
                            last_exc = ValueError(
                                f"OpenAI hız limiti veya geçici sunucu hatası (HTTP {resp.status_code}"
                                f"{f' {err_code}' if err_code else ''}): {err_msg or 'Bir süre sonra tekrar deneyin.'}"
                            )
                            next_round.append(candidate_model)
                            continue
                        if err_msg:
                            raise ValueError(
                                f"OpenAI API hatası (HTTP {resp.status_code}"
                                f"{f' {err_code}' if err_code else ''}): {err_msg}"
                            )
                        resp.raise_for_status()
                    if last_exc is None:
                        break
                    if not next_round or attempt == 1:
                        raise last_exc
                    retryable_candidates = next_round
                    time.sleep(retry_delay)
                if last_exc is not None:
                    raise last_exc
            choices = data.get("choices") or []
            return str(((choices[0] if choices else {}).get("message") or {}).get("content", "")).strip()

        if provider == "anthropic":
            if not api_key:
                raise ValueError("Anthropic API anahtarı yapılandırılmamış.")
            url = f"{base_url}/messages"
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            payload = {
                "model": model,
                "max_tokens": 8192,
                "temperature": self.config.temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            content = data.get("content") or []
            return "\n".join(c.get("text", "") for c in content if c.get("type") == "text").strip()

        if provider == "ollama":
            url = f"{base_url}/api/chat"
            payload = {
                "model": model,
                "stream": False,
                "options": {"temperature": self.config.temperature},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            return str((data.get("message") or {}).get("content", "")).strip()

        raise ValueError(f"Unsupported LLM provider: {provider}")

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema_cls: type[BaseModel] | None = None,
    ) -> dict[str, Any]:
        raw = self.complete_text(system_prompt, user_prompt)
        parsed = _extract_json_block(raw)
        if schema_cls is not None:
            return schema_cls(**parsed).model_dump()
        return parsed

    def test_connection(self) -> dict[str, Any]:
        provider = (self.config.provider or "offline").lower().strip()
        model = self.config.resolved_model()
        if provider == "offline":
            return {
                "ok": True,
                "provider": "offline",
                "model": model,
                "message": "Offline Önizleme modu aktif (harici API anahtarı gerekmez).",
            }
        reply = self.complete_text(
            "You are a connectivity test responder. Reply briefly.",
            "Reply with exactly: OK",
        )
        return {
            "ok": True,
            "provider": provider,
            "model": model,
            "message": f"Bağlantı başarılı ({provider}/{model}): {reply[:80]}",
        }
