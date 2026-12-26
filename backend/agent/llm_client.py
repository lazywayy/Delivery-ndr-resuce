"""Optional LLM client (OpenAI or Gemini) with strict PII masking and cost tracking."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from backend.config import Settings, get_settings
from backend.security.pii import mask_pii_text

logger = logging.getLogger(__name__)


class LLMResult:
    def __init__(self, data: dict[str, Any] | None, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.data = data
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class LLMClient:
    """Thin HTTPX client for structured JSON intent extraction using masked text only."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def enabled(self) -> bool:
        return self.settings.is_llm_enabled

    def estimate_cost_inr(self, input_tokens: int, output_tokens: int) -> float:
        return (
            (input_tokens / 1000.0) * self.settings.llm_cost_per_1k_input_inr
            + (output_tokens / 1000.0) * self.settings.llm_cost_per_1k_output_inr
        )

    def extract_intent(
        self,
        *,
        user_message: str,
        reason_code: str,
        language: str,
        known_pii: dict[str, str] | None = None,
    ) -> LLMResult:
        if not self.enabled:
            return LLMResult(data=None)

        masked_msg = mask_pii_text(user_message, known_pii)
        system_prompt = (
            "You are a logistics NDR intent extractor. Reply ONLY with compact JSON: "
            '{"intent":"reattempt|address_update|prepaid|rto|confirm|deny|unclear",'
            '"day_offset":0|1|2|3|null,"slot":"morning|afternoon|evening"|null,'
            '"line1":str|null,"landmark":str|null,"pincode":str|null,"reason":str|null}. '
            "Never promise refunds or discounts."
        )
        user_prompt = f"NDR reason: {reason_code}\nLanguage: {language}\nMessage: {masked_msg}"

        provider = self.settings.llm_provider.lower()
        try:
            if provider == "openai":
                base = (self.settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
                resp = httpx.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
                    json={
                        "model": self.settings.llm_model,
                        "temperature": 0,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=10.0,
                )
                resp.raise_for_status()
                body = resp.json()
                content = body["choices"][0]["message"]["content"]
                usage = body.get("usage") or {}
                return LLMResult(
                    data=json.loads(content),
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                )

            if provider == "gemini":
                model = self.settings.llm_model or "gemini-2.0-flash"
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.settings.llm_api_key}"
                resp = httpx.post(
                    url,
                    json={
                        "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
                    },
                    timeout=10.0,
                )
                resp.raise_for_status()
                body = resp.json()
                text = body["candidates"][0]["content"]["parts"][0]["text"]
                usage = body.get("usageMetadata") or {}
                return LLMResult(
                    data=json.loads(text),
                    input_tokens=int(usage.get("promptTokenCount") or 0),
                    output_tokens=int(usage.get("candidatesTokenCount") or 0),
                )
        except Exception as exc:
            logger.warning("LLM call failed; falling back to deterministic NLU: %s", exc)
        return LLMResult(data=None)
