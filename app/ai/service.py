"""High-level AI entry point used by the rest of the app."""
from __future__ import annotations

import logging
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from ..config import get_settings
from ..db import get_engine
from ..models import AIUsage
from .anthropic_provider import AnthropicProvider
from .base import AIError, AIProvider, AIRequest, AIResult
from .cli_provider import ClaudeCliProvider
from .fake_provider import FakeProvider
from .json_utils import extract_json
from .openai_provider import OpenAICompatProvider

log = logging.getLogger("symbiosis.ai")
T = TypeVar("T", bound=BaseModel)

_PROVIDERS: dict[str, type[AIProvider]] = {
    "cli": ClaudeCliProvider,
    "anthropic": AnthropicProvider,
    "openai": OpenAICompatProvider,
    "fake": FakeProvider,
}


def get_provider(name: str | None = None) -> AIProvider:
    name = (name or get_settings().ai_provider).lower()
    if name not in _PROVIDERS:
        raise AIError(f"Unknown AI provider '{name}'. Choose from {sorted(_PROVIDERS)}")
    return _PROVIDERS[name]()


def resolve_model(provider: AIProvider, purpose: str) -> str:
    s = get_settings()
    configured = {"generate": s.model_generate, "grade": s.model_grade, "fast": s.model_fast,
                  "verify": s.model_verify, "adjudicate": s.model_adjudicate}.get(purpose, "")
    model = configured or provider.default_model(purpose)
    if not model and purpose in ("verify", "adjudicate"):  # vendors without an Opus-class default: reuse the grading model
        model = s.model_grade or provider.default_model("grade")
    return model


# --- Model floor: question generation and grading must use Sonnet-class or higher -------------------------
_CLAUDE_OK = re.compile(r"sonnet|opus|fable", re.I)
_SMALL = re.compile(r"haiku|mini|nano|lite|small|tiny|instant|flash(?!-?(pro))|\b(1?\d|[1-3]\d)b\b", re.I)
FLOOR_PURPOSES = ("generate", "grade", "verify", "adjudicate")


def model_floor_problem(provider_name: str, model: str, purpose: str) -> str | None:
    """Return a message if `model` is below the Sonnet-class floor for this purpose, else None."""
    if provider_name == "fake" or purpose not in FLOOR_PURPOSES or get_settings().allow_low_tier_models:
        return None
    if not model:
        return f"No model configured for '{purpose}' on provider '{provider_name}'. Set MODEL_{purpose.upper()} to a Sonnet-class or higher model."
    if provider_name in ("cli", "anthropic"):
        if "haiku" in model.lower() or not _CLAUDE_OK.search(model):
            return f"Model '{model}' is below the required minimum (Claude Sonnet) for {purpose}. Use a Sonnet, Opus or Fable model."
    elif _SMALL.search(model):
        return f"Model '{model}' looks like a small model; {purpose} requires a Sonnet-class or higher model."
    return None


def check_model_policy() -> list[str]:
    """Problems with the configured providers/models (empty list = OK). Checked at startup and shown to the admin."""
    s = get_settings()
    problems: list[str] = []
    for name in [s.ai_provider] + ([s.ai_fallback_provider] if s.ai_fallback_provider else []):
        try:
            p = get_provider(name)
        except AIError as e:
            problems.append(str(e))
            continue
        for purpose in FLOOR_PURPOSES:
            msg = model_floor_problem(p.name, resolve_model(p, purpose), purpose)
            if msg:
                problems.append(f"[{p.name}] {msg}")
    return problems


def _log_usage(task: str, res: AIResult | None, provider: str, model: str, ok: bool, seconds: float = 0):
    try:
        with Session(get_engine()) as s:
            s.add(AIUsage(
                task=task, provider=provider, model=model, ok=ok,
                seconds=res.seconds if res else seconds,
                input_tokens=res.input_tokens if res else 0,
                output_tokens=res.output_tokens if res else 0,
                cost_usd=res.cost_usd if res else 0,
            ))
            s.commit()
    except Exception:  # logging must never break a request
        log.exception("failed to log AI usage")


async def ask(
    *, task: str, system: str, prompt: str, purpose: str = "generate",
    max_tokens: int = 8000, meta: dict[str, Any] | None = None,
) -> AIResult:
    s = get_settings()
    names = [s.ai_provider] + ([s.ai_fallback_provider] if s.ai_fallback_provider else [])
    last: Exception | None = None
    for name in names:
        provider = get_provider(name)
        model = resolve_model(provider, purpose)
        problem = model_floor_problem(provider.name, model, purpose)
        if problem:
            last = AIError(problem)
            log.error(problem)
            continue
        try:
            res = await provider.complete(AIRequest(system=system, prompt=prompt, model=model, max_tokens=max_tokens, task=task, meta=meta or {}))
            # the provider may report the model that actually answered (the CLI does) - hold it to the floor too
            problem = model_floor_problem(provider.name, res.model, purpose)
            if problem:
                raise AIError("Provider answered with a disallowed model: " + problem)
            _log_usage(task, res, provider.name, res.model or model, True)
            return res
        except AIError as e:
            log.warning("AI provider %s failed on %s: %s", name, task, e)
            _log_usage(task, None, provider.name, model, False)
            last = e
    raise AIError(str(last))


async def ask_json(
    *, task: str, system: str, prompt: str, schema: type[T], purpose: str = "generate",
    max_tokens: int = 8000, meta: dict[str, Any] | None = None,
    validate=None, retries: int = 1,
) -> tuple[T, AIResult]:
    """Call the model, parse + validate JSON; on failure retry once, telling the model what was wrong."""
    attempt_prompt = prompt
    last_err = ""
    for attempt in range(retries + 1):
        res = await ask(task=task, system=system, prompt=attempt_prompt, purpose=purpose, max_tokens=max_tokens, meta=meta)
        try:
            data = schema.model_validate(extract_json(res.text))
            if validate:
                validate(data)
            return data, res
        except (ValueError, ValidationError) as e:
            last_err = str(e)[:1500]
            log.warning("Invalid JSON from model for %s (attempt %d): %s", task, attempt + 1, last_err)
            attempt_prompt = (
                prompt + "\n\n=====\nYour previous reply was rejected because it was invalid:\n"
                + last_err + "\nReply again with ONLY the corrected JSON."
            )
    raise AIError(f"Model returned invalid output for {task}: {last_err}")
