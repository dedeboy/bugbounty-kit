from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import util

AI_CHAT_PATH = "/chat/completions"
AI_MODELS_PATH = "/models"


class AIError(Exception):
    """Raised when the local LLM endpoint cannot be reached or returns an error."""


@dataclass
class AIConfig:
    base_url: str
    api_key: str
    model: str
    timeout: int = 180
    temperature: float = 0.2
    max_tokens: int = 2048

    def resolved_base(self) -> str:
        base = self.base_url.rstrip("/")
        tail = base.rsplit("/", 1)[-1]
        if not tail.startswith("v") or not tail[1:].isdigit():
            base += "/v1"
        return base


def load_config(model: str | None = None, base_url: str | None = None, timeout: int | None = None) -> AIConfig:
    env = os.environ
    cfg = AIConfig(
        base_url=base_url or env.get("BBKIT_AI_BASE_URL") or "http://127.0.0.1:11434/v1",
        api_key=env.get("BBKIT_AI_API_KEY") or "local",
        model=model or env.get("BBKIT_AI_MODEL") or "",
        timeout=int(timeout or env.get("BBKIT_AI_TIMEOUT") or 180),
        temperature=float(env.get("BBKIT_AI_TEMPERATURE") or 0.2),
    )
    return cfg


def _request(cfg: AIConfig, method: str, path: str, payload: dict | None = None, timeout: int | None = None):
    url = cfg.resolved_base() + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/json",
        "User-Agent": "bbkit",
        "Content-Type": "application/json",
    }
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout or cfg.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:800]
        except Exception:
            pass
        raise AIError(f"LLM endpoint {url} returned HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise AIError(
            f"cannot reach LLM endpoint {url}: {exc.reason}. "
            "Start a local OpenAI-compatible server (e.g. `ollama serve`) or set BBKIT_AI_BASE_URL."
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise AIError(f"LLM request to {url} failed: {exc}") from exc


def list_models(cfg: AIConfig) -> list:
    data = _request(cfg, "GET", AI_MODELS_PATH, timeout=min(cfg.timeout, 10))
    items = data.get("data") or data.get("models") or []
    names = []
    for item in items:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                names.append(str(name))
        elif isinstance(item, str):
            names.append(item)
    return names


def resolve_model(cfg: AIConfig) -> str:
    if cfg.model:
        return cfg.model
    names = list_models(cfg)
    if not names:
        raise AIError("no model configured (set BBKIT_AI_MODEL) and the server reported no models")
    cfg.model = names[0]
    return cfg.model


def chat(messages: list, cfg: AIConfig) -> str:
    model = resolve_model(cfg)
    payload = {
        "model": model,
        "messages": messages,
        "temperature": cfg.temperature,
        "max_tokens": cfg.max_tokens,
        "stream": False,
    }
    data = _request(cfg, "POST", AI_CHAT_PATH, payload)
    choices = data.get("choices") or []
    if not choices:
        raise AIError(f"LLM returned no choices: {json.dumps(data)[:500]}")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not content:
        content = message.get("reasoning_content") or ""
    return str(content).strip()


def quick_check(cfg: AIConfig | None = None) -> tuple:
    """Return (ok, detail) for doctor output without raising."""
    cfg = cfg or load_config()
    t0 = time.monotonic()
    try:
        models = list_models(cfg)
        picked = cfg.model or (models[0] if models else "?")
        elapsed = int((time.monotonic() - t0) * 1000)
        return True, f"{cfg.resolved_base()} model={picked} ({len(models)} available, {elapsed}ms)"
    except AIError as exc:
        return False, str(exc)
