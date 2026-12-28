"""Hosted inference through the Anthropic API.

**This backend is a documented extension point and is NOT exercised in this build.**
ClauseIQ is deliberately zero-cost and runs entirely on local inference, so no run in
``EVAL_RESULTS.md`` used this path and it has never been executed against the live API.
It exists so the model remains swappable, as the original design called for.

If you enable it, note two things:

* ``ANTHROPIC_BASE_URL`` is stripped from the ambient environment by
  ``config.load_dotenv_if_present`` unless ``.env`` sets it explicitly. Some tools export
  it to point at their own gateway, which would silently redirect your traffic.
* Forced tool choice is rejected by current models, so structured output here goes through
  ``output_config.format`` rather than a forced tool call.
"""

from __future__ import annotations

import json
import time
from typing import Any

from clauseiq.config import load_config
from clauseiq.extract.backends.base import LLMResponse
from clauseiq.extract.cache import ResponseCache, cache_key
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.backend.anthropic")


class AnthropicBackend:
    name = "anthropic"

    def __init__(self, model: str | None = None, cache: ResponseCache | None = None) -> None:
        cfg = load_config()
        self.model = model or str(cfg.get("llm.model"))
        self.max_tokens = int(cfg.get("llm.num_predict", 1600)) * 4
        self.cache = cache if cache is not None else ResponseCache()
        self._client = None
        log.warning(
            "the anthropic backend is an untested extension point; this project's "
            "published results were produced entirely by local inference"
        )

    @property
    def client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def _call(
        self, prompt: str, schema: dict[str, Any] | None, system: str | None, extra: str
    ) -> LLMResponse:
        options = {"max_tokens": self.max_tokens}
        key = cache_key(
            backend=self.name, model=self.model, prompt=prompt, schema=schema,
            options=options, extra=extra,
        )
        cached = self.cache.get(key)
        if cached is not None:
            return LLMResponse(
                text=cached.get("text", ""), parsed=cached.get("parsed"),
                prompt_tokens=int(cached.get("prompt_tokens", 0)),
                completion_tokens=int(cached.get("completion_tokens", 0)),
                model=self.model, backend=self.name, cache_hit=True,
            )

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            kwargs["system"] = system
        if schema is not None:
            kwargs["output_config"] = {"format": {"type": "json_schema", "schema": schema}}

        started = time.perf_counter()
        try:
            resp = self.client.messages.create(**kwargs)
        except Exception as exc:
            return LLMResponse(
                model=self.model, backend=self.name,
                latency_s=time.perf_counter() - started,
                error=f"{type(exc).__name__}: {exc}",
            )
        latency = time.perf_counter() - started

        if getattr(resp, "stop_reason", None) == "refusal":
            return LLMResponse(
                model=self.model, backend=self.name, latency_s=latency,
                error="request was declined by the model's safety classifiers",
            )

        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        parsed = None
        error = None
        if schema is not None:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                error = f"structured output was not valid JSON: {exc}"

        out = LLMResponse(
            text=text, parsed=parsed,
            prompt_tokens=int(getattr(resp.usage, "input_tokens", 0) or 0),
            completion_tokens=int(getattr(resp.usage, "output_tokens", 0) or 0),
            latency_s=latency, model=self.model, backend=self.name, error=error,
        )
        if error is None:
            self.cache.put(key, {
                "text": out.text, "parsed": out.parsed,
                "prompt_tokens": out.prompt_tokens,
                "completion_tokens": out.completion_tokens,
            })
        return out

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, system: str | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        return self._call(prompt, schema, system, cache_key_extra)

    def generate_text(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        return self._call(prompt, None, system, cache_key_extra)
