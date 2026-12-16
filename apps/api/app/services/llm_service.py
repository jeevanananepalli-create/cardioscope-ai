"""Chat completions for the follow-up agent.

Any OpenAI-compatible endpoint works; the default is Groq. The agent never depends on
the LLM to be correct about numbers: predictions, trends and track records are computed
in Python and handed to the model, which only writes the briefing around them. If the
LLM is not configured or fails, callers fall back to a deterministic briefing.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from apps.api.app.core.config import Settings
from apps.api.app.core.logging import get_logger


@dataclass
class LlmResult:
    text: str | None
    used: bool
    model: str | None
    error: str | None = None


def configured(settings: Settings) -> bool:
    return bool(settings.llm_api_key)


def complete(settings: Settings, system: str, user: str, *, max_tokens: int = 900) -> LlmResult:
    if not configured(settings):
        return LlmResult(None, False, None, "No LLM key configured (set GROQ_API_KEY or CARDIOSCOPE_LLM_API_KEY).")
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    try:
        response = httpx.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            timeout=settings.llm_timeout_s,
        )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
        text = (message.get("content") or "").strip()
        if not text:
            raise ValueError("the model returned an empty message")
        return LlmResult(text, True, settings.llm_model)
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
        get_logger().warning("LLM call failed: %s", exc)
        return LlmResult(None, False, settings.llm_model, f"The LLM call failed: {exc}")
