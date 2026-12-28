"""Configuration loading.

Every tunable in ClauseIQ lives in ``config.yaml``. This module loads it, validates
the invariants that silently corrupt results when broken (confidence weights that do
not sum to 1.0, a review threshold outside [0, 1]), and exposes dotted-path lookup.

Deliberate omission: ``ANTHROPIC_BASE_URL`` is never read from the ambient
environment. Tools such as Claude Code export it to point at their own gateway, which
would silently redirect this application's traffic and make behaviour depend on which
terminal launched it. It is read only from an explicit ``.env`` entry.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.yaml"


class ConfigError(RuntimeError):
    """Raised when config.yaml is missing or violates an invariant."""


class Config:
    """Read-only view over ``config.yaml`` with dotted-path access."""

    def __init__(self, data: dict[str, Any], path: Path) -> None:
        self._data = data
        self.path = path
        # Recorded so a surface can state plainly that a setting came from the
        # environment rather than from the file on disk.
        self.env_overrides: list[str] = []

    def get(self, dotted: str, default: Any = ...) -> Any:
        """Return the value at ``dotted`` (e.g. ``"scoring.weights.validator"``)."""
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                if default is ...:
                    raise ConfigError(f"missing config key: {dotted}")
                return default
            node = node[part]
        return node

    def path_for(self, name: str) -> Path:
        """Resolve a ``paths.*`` entry to an absolute path under the repo root."""
        return REPO_ROOT / str(self.get(f"paths.{name}"))

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Config(path={self.path!s})"


def _validate(data: dict[str, Any]) -> None:
    """Fail loudly on invariants whose violation would corrupt results quietly."""
    weights = data.get("scoring", {}).get("weights", {})
    if not weights:
        raise ConfigError("scoring.weights is required")
    total = sum(float(v) for v in weights.values())
    if abs(total - 1.0) > 1e-6:
        raise ConfigError(
            f"scoring.weights must sum to 1.0, got {total:.6f} from {weights}. "
            "An unnormalised blend makes every confidence number meaningless."
        )

    threshold = float(data.get("scoring", {}).get("review_threshold", -1))
    if not 0.0 <= threshold <= 1.0:
        raise ConfigError(f"scoring.review_threshold must be in [0, 1], got {threshold}")

    backend = data.get("llm", {}).get("backend")
    # "mock" is the historical alias for "heuristic", kept working so an older config or
    # a stale environment variable does not break on an upgrade.
    valid_backends = {"ollama", "heuristic", "mock", "anthropic"}
    if backend not in valid_backends:
        raise ConfigError(
            f"llm.backend must be one of {sorted(valid_backends)}, got {backend!r}"
        )

    temp = float(data.get("llm", {}).get("temperature", 0.0))
    if temp != 0.0:
        # Not fatal, but it breaks the reproducibility claim the eval rests on.
        import warnings

        warnings.warn(
            f"llm.temperature is {temp}, not 0.0. Evaluation runs will not be "
            "reproducible and EVAL_RESULTS.md numbers will drift between runs.",
            stacklevel=2,
        )


# Environment overrides, deliberately a short allowlist rather than a general
# "any key from any variable" mechanism. These are the settings that must differ between
# ways of running the same image (a container talks to `http://api:8000`, a laptop to
# `http://localhost:8000`), and config.yaml should not have to change to switch. Anything
# that affects a *result* stays in config.yaml, so a number can always be traced to a
# file under version control rather than to someone's shell.
_ENV_OVERRIDES: dict[str, tuple[str, ...]] = {
    "CLAUSEIQ_API_MODE": ("api", "mode"),
    "CLAUSEIQ_API_BASE_URL": ("api", "base_url"),
    "CLAUSEIQ_API_HOST": ("api", "host"),
    "CLAUSEIQ_API_PORT": ("api", "port"),
    # A deployment flips these; the same image then serves the public demo.
    "CLAUSEIQ_DEMO": ("demo", "enabled"),
    "CLAUSEIQ_DEMO_READ_ONLY": ("demo", "read_only"),
    "CLAUSEIQ_LLM_BACKEND": ("llm", "backend"),
}


def _apply_env_overrides(data: dict[str, Any]) -> list[str]:
    """Apply the allowlisted environment overrides. Returns what was overridden."""
    applied: list[str] = []
    for variable, path in _ENV_OVERRIDES.items():
        raw = os.environ.get(variable)
        if raw is None or raw == "":
            continue
        node = data
        for part in path[:-1]:
            node = node.setdefault(part, {})
        key = path[-1]
        current = node.get(key)
        # Keep the YAML value's type so a port stays an int.
        if isinstance(current, bool):
            node[key] = raw.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(current, int):
            try:
                node[key] = int(raw)
            except ValueError:
                continue
        else:
            node[key] = raw
        applied.append(f"{'.'.join(path)}={node[key]!r} (from {variable})")
    return applied


@lru_cache(maxsize=4)
def load_config(path: str | Path | None = None) -> Config:
    """Load and validate configuration. Cached per path."""
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        raise ConfigError(f"config not found: {cfg_path}")
    data = yaml.safe_load(cfg_path.read_text()) or {}
    overrides = _apply_env_overrides(data)
    _validate(data)
    cfg = Config(data, cfg_path)
    cfg.env_overrides = overrides
    return cfg


def load_dotenv_if_present() -> None:
    """Load ``.env`` without letting it override an already-exported variable.

    ``ANTHROPIC_BASE_URL`` is stripped from the ambient environment unless ``.env``
    sets it explicitly, so a gateway exported by an unrelated tool cannot hijack
    this application's traffic.
    """
    env_path = REPO_ROOT / ".env"
    declared: set[str] = set()
    if env_path.exists():
        for raw in env_path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            declared.add(key)
            os.environ.setdefault(key, value)

    if "ANTHROPIC_BASE_URL" not in declared and "ANTHROPIC_BASE_URL" in os.environ:
        os.environ.pop("ANTHROPIC_BASE_URL")
