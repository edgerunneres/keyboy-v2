from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_DEFAULT_MODEL = "qwen-plus"
OPENAI_BASE_URL = "https://api.openai.com/v1"

PROVIDER_PRESETS = {
    "dashscope": {
        "label": "阿里云百炼 / 通义千问",
        "base_url": DASHSCOPE_BASE_URL,
        "model": DASHSCOPE_DEFAULT_MODEL,
        "embedding_model": "",
    },
    "openai": {
        "label": "OpenAI Compatible",
        "base_url": OPENAI_BASE_URL,
        "model": "gpt-4o-mini",
        "embedding_model": "",
    },
    "custom": {
        "label": "自定义 OpenAI-compatible",
        "base_url": "",
        "model": "",
        "embedding_model": "",
    },
}


def _settings_path() -> Path:
    configured = os.getenv("KEYBOY_LLM_SETTINGS_PATH")
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[1] / "data" / "llm_settings.json"


def _read_saved_settings() -> dict[str, Any]:
    path = _settings_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _has_env_api_key() -> bool:
    return bool(os.getenv("KEYBOY_LLM_API_KEY") or os.getenv("DASHSCOPE_API_KEY") or os.getenv("OPENAI_API_KEY"))


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


def _mask_key(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


@dataclass(slots=True)
class LLMResult:
    text: str
    model: str
    provider: str
    used_remote_model: bool
    raw: dict[str, Any] | None = None


@dataclass(slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    provider: str
    used_remote_model: bool
    raw: dict[str, Any] | None = None


class LLMProvider:
    """Small OpenAI-compatible chat client with deterministic fallback."""

    def __init__(self) -> None:
        saved = _read_saved_settings()
        self.provider = (
            os.getenv("KEYBOY_LLM_PROVIDER")
            or saved.get("provider")
            or "dashscope"
        )
        preset = PROVIDER_PRESETS.get(self.provider, PROVIDER_PRESETS["custom"])
        self.api_key = (
            os.getenv("KEYBOY_LLM_API_KEY")
            or os.getenv("DASHSCOPE_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        )
        self.base_url = (
            os.getenv("KEYBOY_LLM_BASE_URL")
            or saved.get("base_url")
            or preset["base_url"]
        ).rstrip("/")
        self.model = os.getenv("KEYBOY_LLM_MODEL") or saved.get("model") or preset["model"]
        self.embedding_model = (
            os.getenv("KEYBOY_EMBEDDING_MODEL")
            or saved.get("embedding_model")
            or preset.get("embedding_model")
            or ""
        )
        self.timeout = float(os.getenv("KEYBOY_LLM_TIMEOUT") or saved.get("timeout") or "60")
        self.online_source_timeout = float(
            os.getenv("KEYBOY_ONLINE_SOURCE_TIMEOUT") or saved.get("online_source_timeout") or "25"
        )
        self.per_source_limit = int(
            os.getenv("KEYBOY_PER_SOURCE_LIMIT") or saved.get("per_source_limit") or "10"
        )
        self.enable_thinking = _coerce_bool(
            os.getenv("KEYBOY_LLM_ENABLE_THINKING"),
            _coerce_bool(saved.get("enable_thinking"), False),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.base_url and self.model and self.model != "openai-compatible-model")

    @staticmethod
    def _default_base_url() -> str:
        if os.getenv("KEYBOY_LLM_BASE_URL"):
            return os.getenv("KEYBOY_LLM_BASE_URL", "")
        if os.getenv("DASHSCOPE_API_KEY"):
            return DASHSCOPE_BASE_URL
        return OPENAI_BASE_URL

    @staticmethod
    def _default_model() -> str:
        if os.getenv("KEYBOY_LLM_MODEL"):
            return os.getenv("KEYBOY_LLM_MODEL", "")
        if os.getenv("DASHSCOPE_API_KEY"):
            return DASHSCOPE_DEFAULT_MODEL
        return "openai-compatible-model"

    def configure(self, data: dict[str, Any], *, persist: bool = False) -> dict[str, Any]:
        provider = data.get("provider") or self.provider or "custom"
        if provider not in PROVIDER_PRESETS:
            provider = "custom"
        preset = PROVIDER_PRESETS[provider]

        if data.get("clear_api_key"):
            self.api_key = ""
        elif data.get("api_key"):
            self.api_key = str(data["api_key"]).strip()

        base_url = data.get("base_url")
        model = data.get("model")
        embedding_model = data.get("embedding_model")
        self.provider = provider
        self.base_url = (str(base_url).strip() if base_url is not None and str(base_url).strip() else preset["base_url"]).rstrip("/")
        self.model = str(model).strip() if model is not None and str(model).strip() else preset["model"]
        self.embedding_model = str(embedding_model).strip() if embedding_model is not None else self.embedding_model
        if "enable_thinking" in data:
            self.enable_thinking = _coerce_bool(data.get("enable_thinking"))
        if data.get("timeout"):
            self.timeout = max(15.0, min(300.0, float(data["timeout"])))
        if data.get("online_source_timeout"):
            self.online_source_timeout = max(8.0, min(60.0, float(data["online_source_timeout"])))
        if data.get("per_source_limit"):
            self.per_source_limit = max(3, min(20, int(data["per_source_limit"])))

        os.environ["KEYBOY_LLM_PROVIDER"] = self.provider
        os.environ["KEYBOY_LLM_BASE_URL"] = self.base_url
        os.environ["KEYBOY_LLM_MODEL"] = self.model
        os.environ["KEYBOY_EMBEDDING_MODEL"] = self.embedding_model
        os.environ["KEYBOY_LLM_ENABLE_THINKING"] = "1" if self.enable_thinking else "0"
        os.environ["KEYBOY_ONLINE_SOURCE_TIMEOUT"] = str(self.online_source_timeout)
        os.environ["KEYBOY_PER_SOURCE_LIMIT"] = str(self.per_source_limit)
        if self.api_key:
            os.environ["KEYBOY_LLM_API_KEY"] = self.api_key

        if persist:
            self.save_settings()
        return self.safe_settings()

    def save_settings(self) -> None:
        """Persist only non-secret model preferences. API keys stay in env or memory."""
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "embedding_model": self.embedding_model,
            "timeout": self.timeout,
            "online_source_timeout": self.online_source_timeout,
            "per_source_limit": self.per_source_limit,
            "enable_thinking": self.enable_thinking,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def safe_settings(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "provider_presets": PROVIDER_PRESETS,
            "api_key_set": bool(self.api_key),
            "api_key_preview": _mask_key(self.api_key),
            "api_key_persistent": False,
            "api_key_source": "environment" if _has_env_api_key() else ("runtime" if self.api_key else "none"),
            "base_url": self.base_url,
            "model": self.model,
            "embedding_model": self.embedding_model,
            "timeout": self.timeout,
            "online_source_timeout": self.online_source_timeout,
            "per_source_limit": self.per_source_limit,
            "enable_thinking": self.enable_thinking,
            "enabled": self.enabled,
            "settings_path": "",
            "settings_persistence": "runtime_only",
        }

    def _chat_completions_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _embeddings_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/embeddings"):
            return base
        return f"{base}/embeddings"

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 2000,
        timeout: float | None = None,
    ) -> LLMResult:
        if not self.enabled:
            return LLMResult(
                text="",
                model="deterministic-fallback",
                provider="local",
                used_remote_model=False,
            )

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if self.enable_thinking:
            payload["enable_thinking"] = True
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._chat_completions_url(),
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            request_timeout = self.timeout if timeout is None else max(3.0, min(float(timeout), self.timeout))
            with urllib.request.urlopen(request, timeout=request_timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
            text = raw["choices"][0]["message"]["content"]
            return LLMResult(text=text, model=self.model, provider=self.base_url, used_remote_model=True, raw=raw)
        except Exception as exc:
            print(f"LLM Error: {exc}")
            return LLMResult(
                text=f"LLM call failed: {exc}",
                model=self.model,
                provider=self.base_url,
                used_remote_model=False,
            )

    def chat_json(self, messages: list[dict[str, str]], *, fallback: Any, timeout: float | None = None) -> tuple[Any, LLMResult]:
        result = self.chat(messages, temperature=0.1, max_tokens=2000, timeout=timeout)
        if not result.used_remote_model:
            return fallback, result

        text = result.text.strip()
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
        if fenced:
            text = fenced.group(1).strip()
        try:
            parsed = json.loads(text)
            if isinstance(parsed, (dict, list)):
                return parsed, result
        except json.JSONDecodeError:
            pass
        return fallback, result

    def embed_texts(self, texts: list[str], *, timeout: float | None = None) -> EmbeddingResult:
        if not self.enabled or not self.embedding_model:
            return EmbeddingResult(
                vectors=[],
                model=self.embedding_model or "",
                provider="local",
                used_remote_model=False,
            )
        payload = {"model": self.embedding_model, "input": texts}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._embeddings_url(),
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            request_timeout = self.timeout if timeout is None else max(3.0, min(float(timeout), self.timeout))
            with urllib.request.urlopen(request, timeout=request_timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
            data_rows = sorted(raw.get("data") or [], key=lambda item: item.get("index", 0))
            vectors = [row.get("embedding") for row in data_rows if isinstance(row.get("embedding"), list)]
            if len(vectors) != len(texts):
                raise ValueError("embedding response size mismatch")
            return EmbeddingResult(
                vectors=[[float(value) for value in vector] for vector in vectors],
                model=raw.get("model") or self.embedding_model,
                provider=self.base_url,
                used_remote_model=True,
                raw=raw,
            )
        except Exception as exc:
            print(f"Embedding Error: {exc}")
            return EmbeddingResult(
                vectors=[],
                model=self.embedding_model,
                provider=self.base_url,
                used_remote_model=False,
            )
