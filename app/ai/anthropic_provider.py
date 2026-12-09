import time

from ..config import get_settings
from .base import AIError, AIProvider, AIRequest, AIResult


class AnthropicProvider(AIProvider):
    name = "anthropic"

    def default_model(self, purpose: str) -> str:
        return "claude-opus-5-5" if purpose in ("verify", "adjudicate") else "claude-sonnet-5-5"  # floor: Sonnet+ everywhere

    def status(self):
        return {"provider": self.name, "auth": "API key" if get_settings().anthropic_api_key else "MISSING ANTHROPIC_API_KEY"}

    async def complete(self, req: AIRequest) -> AIResult:
        import anthropic

        s = get_settings()
        if not s.anthropic_api_key:
            raise AIError("ANTHROPIC_API_KEY is not set")
        client = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key, timeout=s.ai_timeout_seconds)
        t0 = time.time()
        try:
            msg = await client.messages.create(
                model=req.model,
                max_tokens=req.max_tokens,
                system=req.system,
                messages=[{"role": "user", "content": req.prompt}],
            )
        except anthropic.APIError as e:
            raise AIError(f"Anthropic API error: {e}") from e
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return AIResult(
            text=text, provider=self.name, model=req.model,
            input_tokens=msg.usage.input_tokens, output_tokens=msg.usage.output_tokens,
            seconds=time.time() - t0,
        )
