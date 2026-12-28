"""Local inference through Ollama.

The important mechanism here is ``format=<json schema>``. Ollama compiles the schema into
a decoding grammar, so a small model is *constrained* to emit conforming JSON rather than
merely asked to. That is the difference between structured extraction working on a 4B
model and degrading into prose that needs salvaging. ``scripts/preflight.py`` verifies the
running server actually honours it.

``temperature=0`` with a fixed ``seed`` is what makes evaluation runs reproducible.
"""

from __future__ import annotations

import json
import time
from typing import Any

from clauseiq.config import load_config
from clauseiq.extract.backends.base import LLMResponse
from clauseiq.extract.cache import ResponseCache, cache_key
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.backend.ollama")


class OllamaBackend:
    name = "ollama"

    def __init__(self, model: str | None = None, cache: ResponseCache | None = None) -> None:
        cfg = load_config()
        self.model = model or str(cfg.get("llm.model"))
        self.timeout_s = float(cfg.get("llm.timeout_s", 300))
        self.options: dict[str, Any] = {
            "temperature": float(cfg.get("llm.temperature", 0.0)),
            "seed": int(cfg.get("llm.seed", 42)),
            "num_predict": int(cfg.get("llm.num_predict", 1600)),
            "num_ctx": int(cfg.get("llm.num_ctx", 8192)),
        }
        self.cache = cache if cache is not None else ResponseCache()
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import ollama

            self._client = ollama.Client(timeout=self.timeout_s)
        return self._client

    def _call(
        self, prompt: str, schema: dict[str, Any] | None, system: str | None,
        options: dict[str, Any], extra: str,
    ) -> LLMResponse:
        key = cache_key(
            backend=self.name, model=self.model, prompt=prompt, schema=schema,
            options=options, extra=extra,
        )
        cached = self.cache.get(key)
        if cached is not None:
            return LLMResponse(
                text=cached.get("text", ""),
                parsed=cached.get("parsed"),
                prompt_tokens=int(cached.get("prompt_tokens", 0)),
                completion_tokens=int(cached.get("completion_tokens", 0)),
                latency_s=float(cached.get("latency_s", 0.0)),
                model=self.model,
                backend=self.name,
                cache_hit=True,
            )

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        started = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {
                "model": self.model, "messages": messages, "options": options,
            }
            if schema is not None:
                kwargs["format"] = schema
            raw = self.client.chat(**kwargs)
        except Exception as exc:
            return LLMResponse(
                model=self.model, backend=self.name,
                latency_s=time.perf_counter() - started,
                error=f"{type(exc).__name__}: {exc}",
            )
        latency = time.perf_counter() - started

        text = (raw.get("message") or {}).get("content", "") or ""
        parsed: dict[str, Any] | None = None
        error: str | None = None
        if schema is not None:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                # With a schema this should not happen. If it does, the server is not
                # honouring constrained decoding and that is worth surfacing loudly
                # rather than silently returning an empty extraction.
                error = f"schema-constrained output was not valid JSON: {exc}"
                log.error("%s on model %s; first 200 chars: %r", error, self.model, text[:200])

        response = LLMResponse(
            text=text, parsed=parsed,
            prompt_tokens=int(raw.get("prompt_eval_count") or 0),
            completion_tokens=int(raw.get("eval_count") or 0),
            latency_s=latency, model=self.model, backend=self.name, error=error,
        )
        if error is None:
            self.cache.put(key, {
                "text": response.text, "parsed": response.parsed,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "latency_s": response.latency_s,
            })
        return response

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, system: str | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        return self._call(prompt, schema, system, dict(self.options), cache_key_extra)

    def generate_text(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        options = dict(self.options)
        if max_tokens:
            options["num_predict"] = int(max_tokens)
        return self._call(prompt, None, system, options, cache_key_extra)
