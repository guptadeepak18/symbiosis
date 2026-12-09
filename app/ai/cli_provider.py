import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time

from ..config import get_settings
from .base import AIError, AIProvider, AIRequest, AIResult

_SHORT_SYSTEM = "You are a precise JSON API for an education platform. Follow the task instructions in the user message exactly and output only what is asked."


class ClaudeCliProvider(AIProvider):
    """Uses the locally installed Claude Code CLI, authenticated with your Claude subscription."""

    name = "cli"

    def default_model(self, purpose: str) -> str:
        # floor: Sonnet-class or higher everywhere; independent checking (verify/adjudicate) uses the stronger Opus tier
        return "opus" if purpose in ("verify", "adjudicate") else "sonnet"

    def _binary(self) -> str:
        s = get_settings()
        path = shutil.which(s.claude_cli_path)
        if not path:
            raise AIError(f"Claude CLI not found ('{s.claude_cli_path}'). Install Claude Code and log in.")
        return path

    def status(self):
        try:
            return {"provider": self.name, "binary": self._binary(), "auth": "Claude subscription login (CLI)"}
        except AIError as e:
            return {"provider": self.name, "error": str(e)}

    def _run(self, req: AIRequest) -> AIResult:
        s = get_settings()
        cmd = [
            self._binary(), "-p", "--output-format", "json",
            "--tools", "", "--no-session-persistence", "--disable-slash-commands",
            "--strict-mcp-config", "--setting-sources", "",
            "--system-prompt", _SHORT_SYSTEM,
        ]
        if req.model:
            cmd += ["--model", req.model]
        # Keep the real system prompt in the stdin payload (avoids Windows command-line length limits).
        payload = f"{req.system}\n\n=====\n\n{req.prompt}"
        env = dict(os.environ)
        env.pop("ANTHROPIC_API_KEY", None)  # force subscription login, not API billing
        t0 = time.time()
        with tempfile.TemporaryDirectory(prefix="symbiosis-cli-") as cwd:
            try:
                proc = subprocess.run(
                    cmd, input=payload.encode("utf-8"), capture_output=True,
                    timeout=s.ai_timeout_seconds, cwd=cwd, env=env,
                )
            except subprocess.TimeoutExpired as e:
                raise AIError(f"Claude CLI timed out after {s.ai_timeout_seconds}s") from e
        out = proc.stdout.decode("utf-8", "replace").strip()
        if proc.returncode != 0 and not out:
            raise AIError(f"Claude CLI failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')[:500]}")
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            return AIResult(text=out, provider=self.name, model=req.model, seconds=time.time() - t0)
        if data.get("is_error"):
            raise AIError(f"Claude CLI error: {str(data.get('result'))[:500]}")
        usage = data.get("usage") or {}
        used = data.get("modelUsage") or {}  # {actual-model-id: {...}} - record what REALLY answered
        actual = max(used, key=lambda k: (used[k] or {}).get("outputTokens", 0)) if used else req.model
        return AIResult(
            text=data.get("result") or "",
            provider=self.name,
            model=actual,
            input_tokens=int(usage.get("input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cost_usd=float(data.get("total_cost_usd") or 0),  # notional; subscription is not billed per token
            seconds=time.time() - t0,
        )

    async def complete(self, req: AIRequest) -> AIResult:
        return await asyncio.to_thread(self._run, req)
