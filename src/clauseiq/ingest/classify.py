"""Document type classification: rules first, model only when the rules are unsure.

These documents announce themselves. A PAN card says "Income Tax Department", a claim form
says "Policy No". Paying a language model to read a letterhead is a waste of latency and,
on a hosted backend, of money, so a keyword vote decides the easy majority and the model
is called only when the vote is close.

The evaluation reports both classification accuracy and the share of documents that
needed the fallback, because that share is the number which justifies the design.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.prompts import load_prompt
from clauseiq.schemas import DOC_TYPES, UNKNOWN_TYPE

log = get_logger("clauseiq.classify")

# Schema for the fallback call: a closed set, so the model cannot invent a type.
_CLASSIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "doc_type": {"type": "string", "enum": [*DOC_TYPES.keys(), UNKNOWN_TYPE]},
        "confidence": {"type": "number"},
    },
    "required": ["doc_type", "confidence"],
}


@dataclass
class Classification:
    doc_type: str
    confidence: float
    method: str                       # rules | llm | unknown
    scores: dict[str, int] = field(default_factory=dict)
    margin: int = 0


def score_keywords(text: str) -> dict[str, int]:
    """Count keyword hits per document type."""
    low = (text or "").lower()
    scores: dict[str, int] = {}
    for key, spec in DOC_TYPES.items():
        hits = 0
        for kw in spec.keywords:
            # Word-boundary match so "pan" does not fire inside "company".
            hits += len(re.findall(r"\b" + re.escape(kw.lower()) + r"\b", low))
        scores[key] = hits
    return scores


def classify(text: str, backend: Any | None = None) -> Classification:
    """Classify ``text``, falling back to the model only on an unclear margin."""
    cfg = load_config()
    margin_needed = int(cfg.get("classify.rule_margin"))
    allow_llm = bool(cfg.get("classify.llm_fallback", True))

    scores = score_keywords(text)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    margin = best_score - second_score

    if best_score > 0 and margin >= margin_needed:
        # Confidence grows with the margin and saturates; it is a decisiveness measure,
        # not a probability, and is labelled as such wherever it is displayed.
        confidence = min(0.99, 0.60 + 0.10 * margin)
        return Classification(best, round(confidence, 3), "rules", scores, margin)

    if not (allow_llm and backend is not None):
        if best_score > 0:
            return Classification(best, 0.45, "rules", scores, margin)
        return Classification(UNKNOWN_TYPE, 0.0, "unknown", scores, margin)

    descriptions = "\n".join(
        f"- {key}: {spec.label}. Typical markers: {', '.join(spec.keywords[:4])}"
        for key, spec in DOC_TYPES.items()
    )
    prompt = load_prompt("classify_v1").render(
        type_descriptions=descriptions,
        document_text=(text or "")[:2500],
    )
    resp = backend.generate_json(prompt, _CLASSIFY_SCHEMA, cache_key_extra="classify")
    if not resp.ok or not resp.parsed:
        log.warning("classifier fallback failed (%s); keeping the keyword winner", resp.error)
        return Classification(
            best if best_score > 0 else UNKNOWN_TYPE, 0.40, "rules", scores, margin
        )

    doc_type = str(resp.parsed.get("doc_type", UNKNOWN_TYPE))
    if doc_type not in DOC_TYPES and doc_type != UNKNOWN_TYPE:
        doc_type = UNKNOWN_TYPE
    try:
        confidence = float(resp.parsed.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    return Classification(
        doc_type, round(max(0.0, min(1.0, confidence)), 3), "llm", scores, margin
    )
