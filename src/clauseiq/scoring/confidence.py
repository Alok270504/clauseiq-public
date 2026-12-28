"""Confidence blending and review routing.

Field confidence is a weighted blend of three signals, with the weights in
``config.yaml``:

* **the model's self-reported confidence** - cheap to obtain and, for a small local model,
  of unknown reliability. Whether it deserves its weight is not assumed here; it is
  *measured* by the calibration curve in the evaluation. The review threshold is not
  chosen from that curve, and a sweep found it changes no decision on this corpus.
* **the validator outcome** - the most trustworthy signal available, because a PAN either
  matches the published format or it does not. Its weight is second to the model's, but a
  validator failure also forces review directly, whatever the blended score.
* **OCR quality** - the mean per-word recogniser confidence for the page the value was
  read from, or 1.0 for a native text layer.

A validator that has nothing to say contributes ``not_applicable``, scored strictly
between pass and fail. Treating "no rule covers this" as "verified correct" would inflate
every score in the system, which is the single easiest way to make a confidence number
meaningless.
"""

from __future__ import annotations

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.schemas import ExtractedDocument, ExtractedField

log = get_logger("clauseiq.scoring")


def score_field(
    field: ExtractedField,
    *,
    weights: dict[str, float] | None = None,
    validator_scores: dict[str, float] | None = None,
) -> float:
    """Return the blended confidence for one field, and set it on the field."""
    cfg = load_config()
    weights = weights or {k: float(v) for k, v in cfg.get("scoring.weights").items()}
    validator_scores = validator_scores or {
        k: float(v) for k, v in cfg.get("scoring.validator_scores").items()
    }

    validator_component = validator_scores.get(field.validation_status, 0.0)
    blended = (
        weights["llm_confidence"] * max(0.0, min(1.0, float(field.llm_confidence)))
        + weights["validator"] * validator_component
        + weights["ocr_quality"] * max(0.0, min(1.0, float(field.ocr_quality)))
    )
    field.confidence = round(max(0.0, min(1.0, blended)), 4)
    return field.confidence


def score_document(doc: ExtractedDocument) -> ExtractedDocument:
    """Score every field, aggregate to a document score, and decide routing."""
    cfg = load_config()
    weights = {k: float(v) for k, v in cfg.get("scoring.weights").items()}
    validator_scores = {k: float(v) for k, v in cfg.get("scoring.validator_scores").items()}
    required_weight = float(cfg.get("scoring.required_field_weight", 2.0))
    threshold = float(cfg.get("scoring.review_threshold"))
    route_on_fail = bool(cfg.get("scoring.always_review_on_validator_fail", True))

    for field in doc.fields:
        score_field(field, weights=weights, validator_scores=validator_scores)

    # Required fields carry more weight: a missing optional nominee should not drag a
    # document into review the way a missing policy number should.
    if doc.fields:
        total_weight = 0.0
        weighted_sum = 0.0
        for field in doc.fields:
            w = required_weight if field.required else 1.0
            weighted_sum += w * field.confidence
            total_weight += w
        doc.document_confidence = round(weighted_sum / total_weight, 4)
    else:
        doc.document_confidence = 0.0

    reasons: list[str] = []
    if doc.document_confidence < threshold:
        reasons.append(
            f"document confidence {doc.document_confidence:.2f} is below the "
            f"review threshold {threshold:.2f}"
        )

    if route_on_fail:
        failed = [f for f in doc.fields if f.validation_status == "fail"]
        for f in failed:
            reasons.append(f"{f.name}: {f.validation_message or 'validation failed'}")

    # An unreadable document must never be auto-approved on the strength of having
    # extracted nothing to disagree with.
    if not doc.fields:
        reasons.append("no fields were extracted")
    if doc.errors:
        reasons.extend(f"ingestion error: {e}" for e in doc.errors)
    # Nobody can check this document against its page image, so nobody should wave it past.
    reasons.extend(
        f"page {p.page_number} is hidden: {p.image_note}"
        for p in doc.pages if p.image_status == "withheld"
    )
    if doc.doc_type == "unknown":
        reasons.append("document type could not be determined")

    # Checked at ingestion rather than by a field validator, because by the time a field
    # reaches the validators the number has been masked to its last four digits and the
    # checksum is unverifiable by construction. That is the deliberate trade-off: masking
    # wins, and the one check that needs the full number happens where it still exists.
    if doc.aadhaar_checksum_valid is False:
        reasons.append(
            "the Aadhaar number printed on this document fails its Verhoeff checksum, "
            "so it is not a validly formed Aadhaar"
        )

    doc.review_reasons = reasons
    doc.requires_review = bool(reasons)
    return doc
