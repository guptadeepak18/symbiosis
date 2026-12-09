import asyncio
import time

import httpx

from ..config import get_settings
from .base import AIError, AIProvider, AIRequest, AIResult


class OpenAICompatProvider(AIProvider):
    """Any OpenAI-compatible /chat/completions endpoint.

    OPENAI_BASE_URL examples:
      OpenAI      https://api.openai.com/v1
      Gemini      https://generativelanguage.googleapis.com/v1beta/openai
      Mistral     https://api.mistral.ai/v1
      Groq        https://api.groq.com/openai/v1
      OpenRouter  https://openrouter.ai/api/v1
      Ollama      http://localhost:11434/v1
    """

    name = "openai"

    def default_model(self, purpose: str) -> str:
        return ""  # no safe default: you must choose a frontier-class model explicitly (MODEL_GENERATE / MODEL_GRADE)

    def status(self):
        s = get_settings()
        return {"provider": self.name, "base_url": s.openai_base_url, "auth": "API key" if s.openai_api_key else "no key (ok for local servers)"}

    async def complete(self, req: AIRequest) -> AIResult:
        s = get_settings()
        headers = {"Content-Type": "application/json"}
        if s.openai_api_key:
            headers["Authorization"] = f"Bearer {s.openai_api_key}"
        models = [m.strip() for m in req.model.split(",") if m.strip()]  # "a,b,c" = try in this order (OpenRouter fallback routing)
        body = {
            "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": req.prompt}],
            "max_tokens": req.max_tokens,
        }
        if len(models) > 1:
            body["models"] = models[:3]  # OpenRouter accepts at most 3 fallback models per request
        else:
            body["model"] = models[0] if models else req.model
        if s.openai_reasoning_effort:
            body["reasoning"] = {"effort": s.openai_reasoning_effort}
        if s.openai_json_mode:
            body["response_format"] = {"type": "json_object"}
        t0 = time.time()
        data, text = {}, ""
        for wait in (5, 15, 0):  # free tiers rate-limit hard and sometimes answer empty: back off and try again
            try:
                async with httpx.AsyncClient(timeout=s.ai_timeout_seconds) as client:
                    r = await client.post(f"{s.openai_base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
            except httpx.HTTPError as e:  # timeouts / dropped connections: retry, then report the exception type (its message is often empty)
                if wait:
                    await asyncio.sleep(wait)
                    continue
                raise AIError(f"OpenAI-compatible request failed: {type(e).__name__} {e}") from e
            if r.status_code in (429, 502, 503, 504) and wait:
                await asyncio.sleep(wait)
                continue
            if r.status_code >= 400:
                raise AIError(f"OpenAI-compatible API {r.status_code}: {r.text[:400]}")
            data = r.json()
            try:
                text = data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError) as e:
                if wait:
                    await asyncio.sleep(wait)
                    continue
                raise AIError(f"Unexpected response shape: {str(data)[:300]}") from e
            if text.strip():
                break
            if wait:
                await asyncio.sleep(wait)
        if not text.strip():
            raise AIError(f"The model returned an empty reply ({data.get('model') or req.model}); try a different model.")
        usage = data.get("usage") or {}
        return AIResult(
            text=text, provider=self.name, model=data.get("model") or (models[0] if models else req.model),
            input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0),
            seconds=time.time() - t0,
        )
