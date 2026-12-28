"""On-disk response cache.

Local inference is cheap but slow: a full corpus pass takes tens of minutes on a laptop.
Caching turns a re-run into seconds, which is what makes the evaluation practical to
iterate on, and it lets the committed results be replayed without running a model.
Replaying from a fresh clone is untested and needs the same OCR engine (tesseract).

The key covers everything that could change an answer: backend, model, sampling options,
the schema and the full prompt text. Changing a prompt therefore invalidates its entries
rather than silently serving answers produced by the previous instruction set, which is
the failure this cache most needs to avoid.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.cache")


def cache_key(
    *, backend: str, model: str, prompt: str, schema: dict[str, Any] | None,
    options: dict[str, Any], extra: str = "",
) -> str:
    payload = json.dumps(
        {
            "backend": backend,
            "model": model,
            "prompt": prompt,
            "schema": schema,
            "options": {k: options[k] for k in sorted(options)},
            "extra": extra,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class ResponseCache:
    """Content-addressed JSON cache under ``paths.cache``."""

    def __init__(self, enabled: bool | None = None, root: Path | None = None) -> None:
        cfg = load_config()
        self.enabled = bool(cfg.get("llm.cache_enabled", True)) if enabled is None else enabled
        self.root = root or cfg.path_for("cache")
        if self.enabled:
            self.root.mkdir(parents=True, exist_ok=True)
        self.hits = 0
        self.misses = 0

    def _path(self, key: str) -> Path:
        # Two-character shard so a 70-document corpus does not put everything in one dir.
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        path = self._path(key)
        if not path.exists():
            self.misses += 1
            return None
        try:
            data = json.loads(path.read_text())
            self.hits += 1
            return data
        except Exception as exc:
            log.warning("discarding unreadable cache entry %s: %s", path.name, exc)
            self.misses += 1
            return None

    def put(self, key: str, value: dict[str, Any]) -> None:
        if not self.enabled:
            return
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        value = dict(value)
        value["_cached_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
        tmp.replace(path)   # atomic, so an interrupted run leaves no half-written entry

    @property
    def stats(self) -> dict[str, int]:
        return {"hits": self.hits, "misses": self.misses}
