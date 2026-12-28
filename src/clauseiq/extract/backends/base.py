"""Backend interface for language-model calls.

Three implementations exist:

* ``ollama`` - local inference. The default, and the only one exercised in the shipped
  evaluation.
* ``heuristic`` - a deterministic label-matching parser that uses no model at all. It
  keeps the console demo working with nothing loaded, and it doubles as an honest
  **baseline**: comparing the model against it answers "does the model earn its latency?"
  It derives everything from the document text and never reads ground-truth labels, so it
  cannot flatter itself.
* ``anthropic`` - a documented extension point so the model stays swappable, deliberately
  untested because the project is zero-cost by design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class LLMResponse:
    """One backend call."""

    text: str = ""
    parsed: dict[str, Any] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    model: str = ""
    backend: str = ""
    cache_hit: bool = False
    error: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@runtime_checkable
class LLMBackend(Protocol):
    """What the extractor and the RAG answerer require of a backend."""

    name: str
    model: str

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, system: str | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        """Return a response whose ``parsed`` conforms to ``schema``."""
        ...

    def generate_text(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        """Return free-form text."""
        ...
