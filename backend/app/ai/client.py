"""
AI on this computer only, through Ollama. Off unless the user turns it on.

There is no cloud provider, and the address can only be this computer's: _local_base refuses any
other, requests skip the system's proxy and don't follow redirects, and Ollama's own "cloud"
models (which it forwards to ollama.com) are left out and refused.

The choice lives in backend/.env:
  AI_PROVIDER=none|ollama, and optional OLLAMA_MODEL / OLLAMA_BASE_URL
The file is read on every call, so changes apply without a restart.
"""

import asyncio
import json
import logging
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from dotenv import dotenv_values, set_key, unset_key

logger = logging.getLogger(__name__)

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

PROVIDER = "ollama"
LABEL = "Ollama (on your computer)"
DEFAULT_MODEL = "llama3.1"
DEFAULT_BASE_URL = "http://localhost:11434"

NOT_LOCAL = "The Ollama address must be on this computer, like http://localhost:11434."
CLOUD_MODEL = "That model runs on Ollama's servers, not on your computer, so it can't be used here."


class AIError(Exception):
    """User-facing error from the AI integration"""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


# Straight to this computer: no proxy, and nowhere else if the answer is "go there instead"
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)


def _env() -> dict:
    return dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}


def _read(env: dict, name: str) -> str:
    return (env.get(name) or os.getenv(name) or "").strip()


def _local_base(url: str) -> str:
    """The address without a trailing slash or /v1, or AIError if it isn't this computer"""
    try:
        parts = urlsplit(url)
        local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1") and not parts.username
    except ValueError:
        local = False
    if not local:
        raise AIError(NOT_LOCAL)
    base = url.rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def _is_cloud(name: str, details: Optional[dict] = None) -> bool:
    """'gpt-oss:120b-cloud', 'glm-4.6:cloud', or a model Ollama says lives on another host"""
    details = details or {}
    return bool(re.search(r"[:-]cloud$", name, re.IGNORECASE) or details.get("remote_host") or details.get("remote_model"))


def get_config(overrides: Optional[dict] = None, provider: Optional[str] = None) -> dict:
    """The provider, model and address to use; provider None means AI is off"""
    env = _env()
    provider = provider or _read(env, "AI_PROVIDER").lower()
    if provider != PROVIDER:
        return {"provider": None, "label": None, "model": None, "base_url": None}
    overrides = {k: v for k, v in (overrides or {}).items() if v}
    return {
        "provider": PROVIDER,
        "label": LABEL,
        "model": overrides.get("model") or _read(env, "OLLAMA_MODEL") or DEFAULT_MODEL,
        "base_url": overrides.get("base_url") or _read(env, "OLLAMA_BASE_URL") or DEFAULT_BASE_URL,
    }


def is_configured() -> bool:
    return get_config()["provider"] is not None


def settings_view() -> dict:
    """What the Settings screen shows"""
    env = _env()
    return {
        "provider": get_config()["provider"],
        "configured": is_configured(),
        "providers": [{
            "id": PROVIDER,
            "label": LABEL,
            "model": _read(env, "OLLAMA_MODEL") or None,
            "default_model": DEFAULT_MODEL,
            "base_url": _read(env, "OLLAMA_BASE_URL") or None,
            "default_base_url": DEFAULT_BASE_URL,
        }],
    }


def save_settings(provider: Optional[str], model: Optional[str] = None, base_url: Optional[str] = None) -> dict:
    """Turn AI on ('ollama') or off (None). model / base_url: "" goes back to the default."""
    if base_url:
        _local_base(base_url)
    if model and _is_cloud(model):
        raise AIError(CLOUD_MODEL)
    ENV_PATH.touch(exist_ok=True)
    path = str(ENV_PATH)

    def put(name, value):
        if value:
            set_key(path, name, value)
        elif name in _env():
            unset_key(path, name)

    put("AI_PROVIDER", provider or "none")
    if provider:
        if model is not None:
            put("OLLAMA_MODEL", model.strip())
        if base_url is not None:
            put("OLLAMA_BASE_URL", base_url.strip())
    return settings_view()


def _call(base_url: str, path: str, body: Optional[dict] = None, timeout: int = 5) -> dict:
    """The one place the app makes a request: Ollama, on this computer"""
    request = urllib.request.Request(
        _local_base(base_url) + path,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with _opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        logger.error(f"Ollama HTTP {e.code}")
        try:
            reason = json.loads(e.read().decode("utf-8", errors="replace")).get("error")  # Ollama explains itself
        except (ValueError, AttributeError):
            reason = None
        if e.code == 404:
            raise AIError("Ollama doesn't have that model. Check the model name in Settings → AI.") from None
        raise AIError(f"Ollama: {reason}" if isinstance(reason, str) else f"Ollama returned HTTP {e.code}.") from None
    except (OSError, ValueError) as e:  # URLError and timeouts are OSErrors
        raise AIError("Ollama isn't running on your computer. Start it, then try again.") from e


def ollama_models(base_url: Optional[str] = None) -> list:
    """Models installed in Ollama that run on this computer"""
    data = _call(base_url or get_config(provider=PROVIDER)["base_url"], "/api/tags")
    return sorted(m["name"] for m in data.get("models", []) if m.get("name") and not _is_cloud(m["name"], m))


def _parse_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.error("Ollama returned something that isn't JSON")
        raise AIError("Ollama returned an unreadable response. Try again.") from None


async def chat_json(system: str, user: str, max_tokens: int = 2000, timeout: int = 90,
                    schema: Optional[dict] = None, config: Optional[dict] = None) -> dict:
    """
    Send one request and return the reply as a JSON object. The reply is held to `schema`
    (JSON Schema); the prompt must describe the shape too. `config` defaults to get_config().
    """
    config = config or get_config()
    if config["provider"] is None:
        raise AIError("AI is off. Turn it on in Settings → AI.")

    # Only a model listed as installed here gets the data; the list leaves cloud models out
    installed = await asyncio.to_thread(ollama_models, config["base_url"])
    model = config["model"]
    if model not in installed and f"{model}:latest" not in installed:
        raise AIError(CLOUD_MODEL if _is_cloud(model) else "Ollama doesn't have that model. Check the model name in Settings → AI.")

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "think": False,  # thinking models would spend the answer's room on it
        "format": schema or "json",
        "options": {"temperature": 0.3, "num_predict": max(max_tokens * 2, 1000)},
    }
    # Local models can be slow on a laptop
    data = await asyncio.to_thread(_call, config["base_url"], "/api/chat", body, max(timeout, 300))
    content = (data.get("message") or {}).get("content") or ""
    if not content.strip():
        raise AIError("Ollama returned an empty answer. Try another model.")
    return _parse_json(content)


async def test_connection(config: dict) -> dict:
    """A tiny request to check the model works"""
    result = await chat_json(
        'Reply with the JSON object {"ok": true}.',
        "Connection test.",
        max_tokens=50,
        timeout=30,
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False},
        config=config,
    )
    if result.get("ok") is not True:
        raise AIError("Ollama answered, but not as expected. Try another model.")
    return {"ok": True, "provider": config["provider"], "model": config["model"]}
