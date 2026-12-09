from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class AIError(Exception):
    """Raised when a provider call fails."""


@dataclass
class AIResult:
    text: str
    provider: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


@dataclass
class AIRequest:
    system: str
    prompt: str
    model: str
    max_tokens: int = 8000
    task: str = ""
    meta: dict[str, Any] = field(default_factory=dict)  # only used by the fake provider


class AIProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def complete(self, req: AIRequest) -> AIResult: ...

    def default_model(self, purpose: str) -> str:
        return ""

    def status(self) -> dict[str, Any]:
        return {"provider": self.name}
