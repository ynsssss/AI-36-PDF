from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit


def load_local_env(path: str | Path | None = None) -> None:
    """Load only an explicitly scoped repository .env, without overriding env."""
    env_path = Path(path) if path is not None else Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file() or os.environ.get("PYTHON_DOTENV_DISABLED") == "1":
        return
    try:
        from dotenv import load_dotenv
    except ImportError as exc:
        raise RuntimeError("Install the optional llm extra to load .env") from exc
    load_dotenv(dotenv_path=env_path, override=False)


@dataclass(frozen=True)
class OpenRouterConfig:
    api_key: str = field(repr=False)
    model: str
    base_url: str
    timeout_seconds: float

    def __post_init__(self) -> None:
        if not self.api_key or any(
            not 33 <= ord(character) <= 126 for character in self.api_key
        ):
            raise ValueError("OPENROUTER_API_KEY contains invalid HTTP header characters")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> OpenRouterConfig:
        values = os.environ if environ is None else environ
        api_key = values.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY is required")
        model = values.get("OPENROUTER_MODEL", "z-ai/glm-5.3-flash").strip()
        base_url = values.get(
            "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
        ).strip().rstrip("/")
        try:
            timeout_seconds = float(values.get("OPENROUTER_TIMEOUT_SECONDS", "60"))
        except ValueError as exc:
            raise ValueError("OPENROUTER_TIMEOUT_SECONDS must be positive") from exc

        try:
            parsed_url = urlsplit(base_url)
            host = parsed_url.hostname
        except ValueError:
            host = None
            parsed_url = None
        if (
            not model
            or parsed_url is None
            or parsed_url.scheme != "https"
            or not host
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError("OpenRouter model and HTTPS base URL are required")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("OPENROUTER_TIMEOUT_SECONDS must be positive")
        return cls(api_key, model, base_url, timeout_seconds)


_MAX_REQUEST_BYTES = 500_000
_MAX_RESPONSE_BYTES = 2_000_000


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urlopen(request: Request, *, timeout: float):
    """Open one HTTP request without following redirects."""
    return build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class OpenRouterError(RuntimeError):
    """A provider failure that does not expose credentials or response text."""


class OpenRouterClient:
    provider = "openrouter"

    def __init__(self, config: OpenRouterConfig):
        self.config = config
        self.last_response_metadata: dict[str, Any] = {}

    def complete_json(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body = json.dumps({
            "model": self.config.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "stream": False,
        }, ensure_ascii=False).encode("utf-8")
        if len(body) > _MAX_REQUEST_BYTES:
            raise OpenRouterError("OpenRouter request exceeds the local size limit")
        request = Request(
            f"{self.config.base_url}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                response_body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(response_body) > _MAX_RESPONSE_BYTES:
                raise OpenRouterError("OpenRouter response exceeds the local size limit")
            envelope = json.loads(response_body.decode("utf-8"))
        except HTTPError as exc:
            raise OpenRouterError(f"OpenRouter HTTP status {exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise OpenRouterError("OpenRouter network request failed or timed out") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise OpenRouterError("OpenRouter returned invalid JSON") from None

        try:
            content = envelope["choices"][0]["message"]["content"]
            result = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise OpenRouterError("OpenRouter response did not contain a JSON object") from None
        if not isinstance(result, dict):
            raise OpenRouterError("OpenRouter response did not contain a JSON object")
        self.last_response_metadata = {
            'request_id': envelope.get('id'), 'response_model': envelope.get('model'),
            'upstream_provider': envelope.get('provider'),
            'usage': {key:value for key,value in envelope.get('usage', {}).items()
                      if key in {'prompt_tokens','completion_tokens','total_tokens','cost'}
                      and isinstance(value, (int, float)) and not isinstance(value, bool)},
        }
        return result
