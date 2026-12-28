"""Backend registry."""

from __future__ import annotations

from clauseiq.config import load_config
from clauseiq.extract.backends.base import LLMBackend, LLMResponse

__all__ = ["LLMBackend", "LLMResponse", "get_backend", "BACKENDS"]

BACKENDS = ("ollama", "heuristic", "anthropic")


def get_backend(name: str | None = None, model: str | None = None) -> LLMBackend:
    """Instantiate the configured backend.

    ``mock`` is accepted as a historical alias for ``heuristic``.
    """
    cfg = load_config()
    name = (name or str(cfg.get("llm.backend"))).lower()
    if name == "mock":
        name = "heuristic"

    if name == "ollama":
        from clauseiq.extract.backends.ollama_backend import OllamaBackend

        return OllamaBackend(model=model)
    if name == "heuristic":
        from clauseiq.extract.backends.heuristic_backend import HeuristicBackend

        return HeuristicBackend()
    if name == "anthropic":
        from clauseiq.extract.backends.anthropic_backend import AnthropicBackend

        return AnthropicBackend(model=model)
    raise ValueError(f"unknown backend {name!r}; expected one of {BACKENDS}")
