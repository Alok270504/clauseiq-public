"""Logging configuration, driven by ``logging.*`` in config.yaml.

Every line is masked as it is formatted. A log is an output like any other, and a traceback
can quote whatever text the failing code was holding.
"""

from __future__ import annotations

import logging
import sys

from clauseiq.privacy import redact_aadhaar_in_text

_CONFIGURED = False


class MaskingFormatter(logging.Formatter):
    """Formats a record, traceback included, then masks any Aadhaar number in it."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_aadhaar_in_text(super().format(record)) or ""


def setup_logging(level: str | None = None, fmt: str | None = None) -> None:
    """Configure root logging once. Safe to call repeatedly."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    try:
        from clauseiq.config import load_config

        cfg = load_config()
        level = level or str(cfg.get("logging.level", "INFO"))
        fmt = fmt or str(cfg.get("logging.format", "%(asctime)s %(levelname)s %(message)s"))
    except Exception:  # config problems must not stop us from reporting them
        level = level or "INFO"
        fmt = fmt or "%(asctime)s %(levelname)-7s %(name)-28s %(message)s"

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(MaskingFormatter(fmt))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))

    # These libraries are chatty at INFO and drown out our own pipeline logs.
    for noisy in ("httpx", "httpcore", "chromadb", "sentence_transformers", "urllib3", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
