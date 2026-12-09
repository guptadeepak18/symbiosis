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
        body = {
            "model": req.model,
            "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": req.prompt}],
            "max_tokens": req.max_tokens,
        }
        if s.openai_json_mode:
            body["response_format"] = {"type": "json_object"}
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=s.ai_timeout_seconds) as client:
                r = await client.post(f"{s.openai_base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
        except httpx.HTTPError as e:
            raise AIError(f"OpenAI-compatible request failed: {e}") from e
        if r.status_code >= 400:
            raise AIError(f"OpenAI-compatible API {r.status_code}: {r.text[:400]}")
        data = r.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise AIError(f"Unexpected response shape: {str(data)[:300]}") from e
        usage = data.get("usage") or {}
        return AIResult(
            text=text, provider=self.name, model=req.model,
            input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0),
            seconds=time.time() - t0,
        )
