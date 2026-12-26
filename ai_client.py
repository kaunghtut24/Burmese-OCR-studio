"""OpenAI-compatible AI refinement layer for Burmese OCR Studio.

Works with cloud APIs and local servers that expose the standard
``/chat/completions`` and ``/models`` endpoints (OpenAI, OpenRouter, Groq,
Together, Mistral, Ollama, LM Studio, vLLM, and similar providers).

The provider only receives the text selected for refinement — never the PDF
itself or the rendered page images.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

DEFAULT_INSTRUCTION = (
    "Correct OCR errors in Burmese and English, fix spelling, character shapes, "
    "spacing, and punctuation, and keep the original meaning and layout."
)
DEFAULT_TEMPERATURE = 0.1
DEFAULT_TIMEOUT_SECONDS = 120.0
MIN_TIMEOUT_SECONDS = 10.0
MAX_TIMEOUT_SECONDS = 600.0
MIN_TEMPERATURE = 0.0
MAX_TEMPERATURE = 2.0
MAX_TEXT_CHARS = 80_000
MAX_INSTRUCTION_CHARS = 4_000
TEST_TIMEOUT_SECONDS = 20.0
REASONING_EFFORTS = ("auto", "none", "low", "medium", "high")
DEFAULT_REASONING_EFFORT = "auto"

SYSTEM_PROMPT = """You are an expert Burmese (Myanmar) and English OCR proofreader and text editor.

The user gives you text extracted by OCR from a scanned document, plus an instruction.
Return the corrected text only.

Default rules unless the user's instruction says otherwise:
- Fix OCR recognition errors in Burmese script and in English words.
- Make sure Myanmar Unicode characters are properly formed and in the right order; fix broken or missing diacritics, misplaced vowels and tone marks, and malformed consonant clusters.
- Fix obvious English misspellings, wrong lookalike characters, spacing, capitalization and punctuation.
- Preserve the author's meaning, names, numbers and paragraph structure. Keep the original Burmese/English mix; do not translate unless the instruction explicitly asks for translation.
- Do not summarize, explain, add commentary, invent content, or wrap the answer in Markdown code fences.
- If the text is already correct, return it unchanged.

Output only the final corrected text, with no preface or notes."""


class AIError(Exception):
    """Error that can be shown directly to the user."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, min(maximum, float(raw)))
    except ValueError:
        return default


def _normalize_reasoning_effort(raw: Any, *, strict: bool = True) -> str:
    value = str(raw or "").strip().lower() or DEFAULT_REASONING_EFFORT
    if value not in REASONING_EFFORTS:
        if strict:
            raise AIError(
                "Reasoning effort must be one of: " + ", ".join(REASONING_EFFORTS) + ".",
                400,
            )
        return DEFAULT_REASONING_EFFORT
    return value


def _env_reasoning_effort() -> str | None:
    raw = os.environ.get("BURMESE_OCR_AI_REASONING_EFFORT", "").strip()
    if not raw:
        return None
    return _normalize_reasoning_effort(raw, strict=False)


def _is_local_base_url(url: str) -> bool:
    """True for localhost, LAN, link-local and other private provider hosts."""
    try:
        host = (urlparse(url or "").hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
    )


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def normalize_base_url(raw: str | None) -> str:
    """Return a clean OpenAI-compatible base URL (usually ending in /v1)."""
    value = str(raw or "").strip()
    if not value:
        return ""
    value = value.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AIError(
            "Base URL must be a full http:// or https:// address, for example "
            "https://api.openai.com/v1.",
            400,
        )
    suffix = "/chat/completions"
    if parsed.path.rstrip("/").endswith(suffix):
        value = value[: -len(suffix)].rstrip("/")
        parsed = urlparse(value)
    if not parsed.path.strip("/"):
        value = f"{parsed.scheme}://{parsed.netloc}/v1"
    return value.rstrip("/")


def _safe_normalize_base_url(raw: str | None) -> str:
    try:
        return normalize_base_url(raw)
    except AIError:
        return ""


def _origin(url: str) -> tuple[str, str]:
    parsed = urlparse(url or "")
    return (parsed.scheme.lower(), parsed.netloc.lower())


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 4:
        return "••••"
    return f"••••{key[-4:]}"


def _default_settings() -> dict[str, Any]:
    instruction = os.environ.get("BURMESE_OCR_AI_INSTRUCTION", "").strip()
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        instruction = instruction[:MAX_INSTRUCTION_CHARS]
    return {
        "base_url": _safe_normalize_base_url(os.environ.get("BURMESE_OCR_AI_BASE_URL")),
        "api_key": os.environ.get("BURMESE_OCR_AI_API_KEY", "").strip(),
        "model": os.environ.get("BURMESE_OCR_AI_MODEL", "").strip()[:200],
        "temperature": _env_float(
            "BURMESE_OCR_AI_TEMPERATURE",
            DEFAULT_TEMPERATURE,
            MIN_TEMPERATURE,
            MAX_TEMPERATURE,
        ),
        "timeout_seconds": _env_float(
            "BURMESE_OCR_AI_TIMEOUT",
            DEFAULT_TIMEOUT_SECONDS,
            MIN_TIMEOUT_SECONDS,
            MAX_TIMEOUT_SECONDS,
        ),
        "instruction": instruction or DEFAULT_INSTRUCTION,
        "reasoning_effort": _env_reasoning_effort() or DEFAULT_REASONING_EFFORT,
    }


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _client_timeout(timeout_seconds: float) -> httpx.Timeout:
    timeout = _clamp(float(timeout_seconds), MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS)
    return httpx.Timeout(timeout, connect=min(20.0, timeout))


def _provider_error_text(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return re.sub(r"\s+", " ", text)[:300]
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("code") or error.get("type")
            if message:
                return re.sub(r"\s+", " ", str(message))[:300]
        elif isinstance(error, str) and error.strip():
            return re.sub(r"\s+", " ", error.strip())[:300]
        for key in ("detail", "message"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return re.sub(r"\s+", " ", value.strip())[:300]
    return ""


def _raise_provider_error(response: httpx.Response, action: str) -> None:
    status_code = response.status_code
    if 200 <= status_code < 300:
        return
    detail = _provider_error_text(response)
    if status_code in (401, 403):
        message = "The AI provider rejected the API key. Check the key in AI settings."
    elif status_code == 404:
        message = (
            f"The AI provider returned 404 while {action}. Check the base URL "
            "(it usually ends in /v1) and the model name."
        )
    elif status_code == 429:
        message = "The AI provider rate-limited the request (429). Wait a moment and try again."
    elif status_code >= 500:
        message = f"The AI provider had a server error ({status_code}). Try again shortly."
    else:
        message = f"The AI provider returned an error ({status_code})."
    if detail:
        message = f"{message} {detail}"
    raise AIError(message[:700], 502)


def _extract_content(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0]
    if not isinstance(choice, dict):
        return ""
    message = choice.get("message")
    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = choice.get("text")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return ""


def _extract_reasoning(data: Any) -> str:
    """Return hidden reasoning text some providers include separately."""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0]
    if not isinstance(choice, dict):
        return ""
    message = choice.get("message")
    if not isinstance(message, dict):
        return ""
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _provider_rejects_reasoning_effort(response: httpx.Response) -> bool:
    """Detect providers that do not accept the optional reasoning_effort field."""
    if response.status_code not in (400, 422):
        return False
    detail = _provider_error_text(response).lower()
    if "reasoning" not in detail:
        return False
    return any(
        token in detail
        for token in (
            "reasoning_effort",
            "reasoning effort",
            "unrecognized",
            "unknown",
            "unexpected",
            "extra",
            "not permitted",
            "invalid",
        )
    )


def clean_model_output(raw: str) -> str:
    """Strip reasoning preambles and code fences from a model response."""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    # Some reasoning models prepend their scratchpad as a think block.
    think_open = "<" + "think>"
    think_close = "</" + "think>"
    while text.lstrip().lower().startswith(think_open):
        stripped = text.lstrip()
        end = stripped.lower().find(think_close)
        if end == -1:
            text = stripped[len(think_open) :].strip()
            break
        text = stripped[end + len(think_close) :].strip()

    if text.startswith("```"):
        match = re.match(r"^```[^\n]*\n(.*?)\n?```\s*$", text, flags=re.S)
        if match:
            text = match.group(1).strip()
    return text.strip()


class AISettingsStore:
    """Persistent AI provider settings kept in the local data directory."""

    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / "ai_settings.json"
        self._lock = threading.RLock()

    def _load_with_meta(self) -> tuple[dict[str, Any], bool]:
        with self._lock:
            settings = _default_settings()
            stored_reasoning = False
            try:
                raw = self.path.read_text(encoding="utf-8")
                data = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                data = None
            if isinstance(data, dict):
                if "base_url" in data:
                    settings["base_url"] = _safe_normalize_base_url(data.get("base_url"))
                if isinstance(data.get("api_key"), str):
                    settings["api_key"] = data["api_key"].strip()
                if isinstance(data.get("model"), str):
                    settings["model"] = data["model"].strip()[:200]
                if "reasoning_effort" in data:
                    stored_reasoning = True
                    settings["reasoning_effort"] = _normalize_reasoning_effort(
                        data.get("reasoning_effort"), strict=False
                    )
                if "temperature" in data:
                    try:
                        value = float(data["temperature"])
                        if value == value:  # reject NaN
                            settings["temperature"] = _clamp(
                                value, MIN_TEMPERATURE, MAX_TEMPERATURE
                            )
                    except (TypeError, ValueError):
                        pass
                if "timeout_seconds" in data:
                    try:
                        value = float(data["timeout_seconds"])
                        if value == value:
                            settings["timeout_seconds"] = _clamp(
                                value, MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS
                            )
                    except (TypeError, ValueError):
                        pass
                if isinstance(data.get("instruction"), str):
                    instruction = data["instruction"].strip()
                    settings["instruction"] = (
                        instruction[:MAX_INSTRUCTION_CHARS] if instruction else DEFAULT_INSTRUCTION
                    )
            if (
                not stored_reasoning
                and _env_reasoning_effort() is None
                and _is_local_base_url(settings["base_url"])
            ):
                # Local reasoning models (LM Studio, Ollama, vLLM) can spend all
                # their time in hidden reasoning and never return corrected text.
                # Default them to reasoning off unless the user opts in.
                settings["reasoning_effort"] = "none"
            return settings, stored_reasoning

    def load(self) -> dict[str, Any]:
        return self._load_with_meta()[0]

    def _save(self, settings: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self.path)

    def public(self) -> dict[str, Any]:
        settings = self.load()
        return {
            "configured": bool(settings["base_url"] and settings["model"]),
            "base_url": settings["base_url"],
            "model": settings["model"],
            "temperature": settings["temperature"],
            "timeout_seconds": settings["timeout_seconds"],
            "instruction": settings["instruction"],
            "reasoning_effort": settings["reasoning_effort"],
            "has_api_key": bool(settings["api_key"]),
            "api_key_hint": _mask_key(settings["api_key"]),
        }

    def update(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise AIError("Invalid AI settings payload.", 400)
        with self._lock:
            settings, stored_reasoning = self._load_with_meta()
            stored_base_url = settings["base_url"]

            if "base_url" in payload:
                settings["base_url"] = normalize_base_url(payload.get("base_url") or "")

            if "model" in payload:
                model = str(payload.get("model") or "").strip()
                if len(model) > 200:
                    raise AIError("The model name is too long (maximum 200 characters).", 400)
                settings["model"] = model

            if "reasoning_effort" in payload:
                settings["reasoning_effort"] = _normalize_reasoning_effort(
                    payload.get("reasoning_effort")
                )
            elif not stored_reasoning and _is_local_base_url(settings["base_url"]):
                settings["reasoning_effort"] = "none"

            if "temperature" in payload:
                try:
                    temperature = float(payload["temperature"])
                except (TypeError, ValueError):
                    raise AIError("Temperature must be a number between 0 and 2.", 400) from None
                if temperature != temperature or not (
                    MIN_TEMPERATURE <= temperature <= MAX_TEMPERATURE
                ):
                    raise AIError("Temperature must be between 0 and 2.", 400)
                settings["temperature"] = round(temperature, 3)

            if "timeout_seconds" in payload:
                try:
                    timeout = float(payload["timeout_seconds"])
                except (TypeError, ValueError):
                    raise AIError("Timeout must be a number of seconds.", 400) from None
                if timeout != timeout or not (
                    MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS
                ):
                    raise AIError(
                        f"Timeout must be between {MIN_TIMEOUT_SECONDS:g} and "
                        f"{MAX_TIMEOUT_SECONDS:g} seconds.",
                        400,
                    )
                settings["timeout_seconds"] = round(timeout, 1)

            if "instruction" in payload:
                instruction = str(payload.get("instruction") or "").strip()
                if len(instruction) > MAX_INSTRUCTION_CHARS:
                    raise AIError(
                        f"The instruction is too long (maximum {MAX_INSTRUCTION_CHARS} characters).",
                        400,
                    )
                settings["instruction"] = instruction or DEFAULT_INSTRUCTION

            if payload.get("clear_api_key"):
                settings["api_key"] = ""
            elif "api_key" in payload and str(payload.get("api_key") or "").strip():
                key = str(payload["api_key"]).strip()
                if len(key) > 500:
                    raise AIError("That API key is too long.", 400)
                settings["api_key"] = key
            elif settings["base_url"] != stored_base_url and _origin(
                settings["base_url"]
            ) != _origin(stored_base_url):
                # Never silently forward a saved key to a different provider origin.
                settings["api_key"] = ""

            if bool(settings["base_url"]) != bool(settings["model"]):
                if settings["base_url"]:
                    raise AIError(
                        "Enter a model name as well, or clear the base URL to disconnect.", 400
                    )
                raise AIError(
                    "Enter the provider base URL as well, or clear the model to disconnect.", 400
                )

            self._save(settings)
            return self.public()

    def _draft(self, payload: Any) -> dict[str, Any]:
        settings = self.load()
        stored_base_url = settings["base_url"]
        if not isinstance(payload, dict):
            return settings
        if payload:
            if "base_url" in payload:
                settings["base_url"] = normalize_base_url(payload.get("base_url") or "")
            if "model" in payload:
                settings["model"] = str(payload.get("model") or "").strip()[:200]
            if "reasoning_effort" in payload:
                settings["reasoning_effort"] = _normalize_reasoning_effort(
                    payload.get("reasoning_effort")
                )
            if "temperature" in payload:
                try:
                    value = float(payload["temperature"])
                except (TypeError, ValueError):
                    raise AIError("Temperature must be a number between 0 and 2.", 400) from None
                if value != value or not (MIN_TEMPERATURE <= value <= MAX_TEMPERATURE):
                    raise AIError("Temperature must be between 0 and 2.", 400)
                settings["temperature"] = value
            if "timeout_seconds" in payload:
                try:
                    value = float(payload["timeout_seconds"])
                except (TypeError, ValueError):
                    raise AIError("Timeout must be a number of seconds.", 400) from None
                if value != value or not (
                    MIN_TIMEOUT_SECONDS <= value <= MAX_TIMEOUT_SECONDS
                ):
                    raise AIError(
                        f"Timeout must be between {MIN_TIMEOUT_SECONDS:g} and "
                        f"{MAX_TIMEOUT_SECONDS:g} seconds.",
                        400,
                    )
                settings["timeout_seconds"] = value
            if "instruction" in payload:
                settings["instruction"] = (
                    str(payload.get("instruction") or "").strip() or DEFAULT_INSTRUCTION
                )
            if payload.get("clear_api_key"):
                settings["api_key"] = ""
            elif "api_key" in payload and str(payload.get("api_key") or "").strip():
                settings["api_key"] = str(payload["api_key"]).strip()
            elif _origin(settings["base_url"]) != _origin(stored_base_url):
                # Testing a different host must not leak the saved key.
                settings["api_key"] = ""
        return settings

    # ------------------------------------------------------------- public ops
    def test_connection(self, payload: Any = None) -> dict[str, Any]:
        """Check that the provider is reachable and list available models."""
        draft = self._draft(payload)
        base_url = draft["base_url"]
        if not base_url:
            raise AIError("Enter the provider base URL before testing the connection.", 400)
        _, models_url = _endpoints(base_url)
        timeout_seconds = min(TEST_TIMEOUT_SECONDS, float(draft["timeout_seconds"]))
        timeout = _client_timeout(timeout_seconds)
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.get(models_url, headers=_headers(draft["api_key"]))
        except httpx.TimeoutException:
            raise AIError(
                f"The provider did not answer within {timeout_seconds:g} seconds. "
                "Check the base URL and that the server is running.",
                504,
            ) from None
        except httpx.RequestError as exc:
            raise AIError(
                f"Could not connect to {base_url}. Check the base URL and your connection. "
                f"({exc.__class__.__name__})",
                502,
            ) from None
        _raise_provider_error(response, "listing models")
        try:
            data = response.json()
        except ValueError:
            raise AIError(
                "The provider answered, but /models did not return JSON. Check the base URL.",
                502,
            ) from None
        raw_models = data.get("data") if isinstance(data, dict) else None
        if not isinstance(raw_models, list):
            raw_models = data.get("models") if isinstance(data, dict) else None
        models: list[str] = []
        if isinstance(raw_models, list):
            for item in raw_models:
                model_id = item.get("id") if isinstance(item, dict) else item
                if isinstance(model_id, str) and model_id.strip():
                    models.append(model_id.strip())
        model = draft["model"]
        model_available: bool | None = None
        if model:
            model_available = any(item.lower() == model.lower() for item in models)
        message = f"Connected — found {len(models)} model{'s' if len(models) != 1 else ''}."
        if model and model_available is False:
            message += f" “{model}” is not in the list, but some providers limit /models."
        return {
            "ok": True,
            "message": message,
            "models": models[:200],
            "count": len(models),
            "model_available": model_available,
        }

    def refine(self, text: str, instruction: str | None = None) -> str:
        """Send one block of OCR text to the configured provider for correction."""
        if not isinstance(text, str):
            raise AIError("Text to refine must be a string.", 400)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            raise AIError("There is no text on this page to refine.", 400)
        if len(text) > MAX_TEXT_CHARS:
            raise AIError(
                f"This page has too much text to send at once ({len(text):,} characters; "
                f"the limit is {MAX_TEXT_CHARS:,}).",
                400,
            )

        settings = self.load()
        if not (settings["base_url"] and settings["model"]):
            raise AIError(
                "Connect an AI provider in AI settings before refining text.", 400
            )

        run_instruction = (instruction if instruction is not None else "").strip()
        if not run_instruction:
            run_instruction = settings["instruction"] or DEFAULT_INSTRUCTION
        if len(run_instruction) > MAX_INSTRUCTION_CHARS:
            raise AIError(
                f"The instruction is too long (maximum {MAX_INSTRUCTION_CHARS:,} characters).",
                400,
            )

        chat_url, _ = _endpoints(settings["base_url"])
        user_content = (
            f"Instruction:\n{run_instruction}\n\n"
            "OCR text (Burmese and/or English):\n"
            f"<<<OCR_TEXT\n{text}\nOCR_TEXT>>>"
        )
        payload = {
            "model": settings["model"],
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": settings["temperature"],
            "stream": False,
        }
        reasoning_effort = settings["reasoning_effort"]
        if reasoning_effort and reasoning_effort != "auto":
            payload["reasoning_effort"] = reasoning_effort
        timeout = _client_timeout(settings["timeout_seconds"])
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(
                    chat_url,
                    headers=_headers(settings["api_key"]),
                    json=payload,
                )
                if (
                    "reasoning_effort" in payload
                    and _provider_rejects_reasoning_effort(response)
                ):
                    # Some OpenAI-compatible servers reject the optional field.
                    payload.pop("reasoning_effort", None)
                    response = client.post(
                        chat_url,
                        headers=_headers(settings["api_key"]),
                        json=payload,
                    )
        except httpx.TimeoutException:
            hint = (
                "Set Reasoning effort to Off in AI settings, or raise the timeout. "
                if settings["reasoning_effort"] != "none"
                else "Raise the timeout in AI settings. "
            )
            raise AIError(
                f"The AI provider did not respond within {settings['timeout_seconds']:g} seconds. "
                f"{hint}Try a smaller page or a faster model.",
                504,
            ) from None
        except httpx.RequestError as exc:
            raise AIError(
                f"Could not reach the AI provider at {settings['base_url']}. Check the base URL "
                f"and that the provider is running. ({exc.__class__.__name__})",
                502,
            ) from None
        _raise_provider_error(response, "calling chat/completions")
        try:
            data = response.json()
        except ValueError:
            raise AIError(
                "The AI provider returned a response that was not valid JSON.", 502
            ) from None
        content = _extract_content(data)
        if not content.strip():
            if _extract_reasoning(data).strip():
                raise AIError(
                    "The AI model returned only its hidden reasoning and no corrected text. "
                    "Set Reasoning effort to Off in AI settings, raise the timeout, or try "
                    "a different model.",
                    502,
                )
            raise AIError(
                "The AI provider returned an empty response. Try a different model or instruction.",
                502,
            )
        cleaned = clean_model_output(content)
        if not cleaned:
            raise AIError("The AI provider returned an empty response.", 502)
        return cleaned


def _endpoints(base_url: str) -> tuple[str, str]:
    base = base_url.rstrip("/")
    return f"{base}/chat/completions", f"{base}/models"
