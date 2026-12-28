"""Extraction orchestration: ingest, classify, extract, correct, validate, score.

This is the pipeline's spine. Each stage records how it behaved on the artifact, so an
output can always be explained: which prompt version ran, which model, whether the answer
came from cache, how long it took, which validators fired, and why the document was or was
not routed to a human. That full trace is also the data capture for the explainable
decision-memo roadmap item.
"""

from __future__ import annotations

import subprocess
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from clauseiq.config import REPO_ROOT
from clauseiq.entities import FIELD_ENTITY_KINDS, entity_id
from clauseiq.extract.backends import LLMBackend, get_backend
from clauseiq.extract.corrections import correct
from clauseiq.ingest import IngestedDocument, ingest_pdf
from clauseiq.ingest.classify import classify
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import assert_no_full_aadhaar, mask_aadhaar, redact_aadhaar_in_text
from clauseiq.prompts import load_prompt
from clauseiq.schemas import (
    DOC_TYPES, UNKNOWN_TYPE, ExtractedDocument, ExtractedField,
    extraction_json_schema, spec,
)
from clauseiq.scoring import score_document
from clauseiq.validate.runner import run_validators

log = get_logger("clauseiq.extract")

EXTRACT_PROMPT = "extract_v1"


@lru_cache(maxsize=1)
def git_sha() -> str:
    """Short commit SHA, recorded on every artifact so a number is traceable to code."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def field_instructions(doc_type: str) -> str:
    """Render the per-field instruction block for the extraction prompt."""
    lines = []
    for f in spec(doc_type).fields:
        flag = "required" if f.required else "optional"
        lines.append(f"- {f.name} ({flag}): {f.description}")
    return "\n".join(lines)


def _ocr_quality_for_page(ingested: IngestedDocument, page: int | None) -> float:
    """OCR confidence for the page a value was read from.

    Falls back to the document mean when the page number is out of range, which happens
    when a model reports a page that does not exist. That is itself worth not crashing on.
    """
    if page is None:
        return ingested.mean_ocr_confidence
    for p in ingested.pages:
        if p.page_number == page:
            if not p.used_ocr:
                return 1.0
            return p.ocr_confidence if p.ocr_confidence is not None else 0.5
    return ingested.mean_ocr_confidence


def _coerce_field(
    name: str, raw: Any, doc_type: str, ingested: IngestedDocument
) -> ExtractedField:
    """Turn one raw model field into a validated ``ExtractedField``."""
    field_spec = spec(doc_type).spec_for(name)
    kind = field_spec.kind if field_spec else "text"
    required = field_spec.required if field_spec else False

    value: Any = None
    page: int | None = None
    span: str | None = None
    confidence = 0.0

    if isinstance(raw, dict):
        value = raw.get("value")
        try:
            page = int(raw.get("source_page") or 1)
        except (TypeError, ValueError):
            page = 1
        span = raw.get("source_span") or None
        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
    elif raw is not None:
        # A backend that returned a bare scalar rather than the field object.
        value = raw
        confidence = 0.5

    if isinstance(value, str):
        value = value.strip() or None
    elif value is not None:
        value = str(value)

    # Belt and braces. Ingestion already masked the text the model saw, so this should
    # never fire; if a model ever reconstructs or hallucinates a full number, it is
    # masked here rather than persisted.
    if kind == "aadhaar":
        value = mask_aadhaar(value)
    else:
        value = redact_aadhaar_in_text(value) if isinstance(value, str) else value
    span = redact_aadhaar_in_text(span)

    answer = value
    value, rule = correct(kind, answer, ingested.full_text)

    return ExtractedField(
        name=name,
        value=value,
        source_page=page,
        source_span=(span or "")[:300] or None,
        llm_confidence=max(0.0, min(1.0, confidence)),
        ocr_quality=_ocr_quality_for_page(ingested, page),
        required=required,
        kind=kind,
        entity_id=entity_id(FIELD_ENTITY_KINDS[name], value)
        if name in FIELD_ENTITY_KINDS else None,
        model_value=answer if rule else None,
        changed_by_rule=rule,
    )


def extract_document(
    pdf_path: str | Path,
    *,
    doc_id: str | None = None,
    backend: LLMBackend | None = None,
    doc_type: str | None = None,
    reference_name: str | None = None,
    save_images: bool = True,
    content: bytes | None = None,
    masked_copy: bool = False,
) -> ExtractedDocument:
    """Run the full pipeline over one PDF.

    ``doc_type`` forces a type, bypassing classification; used by the evaluation to
    measure extraction quality independently of classification quality.
    ``reference_name`` is the customer-master name for the name check. Without it the check is skipped.
    ``content`` and ``masked_copy`` are for uploads; see ``ingest_pdf``.
    """
    out = _run_pipeline(
        pdf_path, doc_id=doc_id, backend=backend, doc_type=doc_type,
        reference_name=reference_name, save_images=save_images, content=content,
        masked_copy=masked_copy,
    )
    # Nothing leaves here carrying a full Aadhaar, however early the pipeline stopped.
    assert_no_full_aadhaar(out.as_dict(), context=f"extraction artifact {out.doc_id}")
    return out


def _run_pipeline(
    pdf_path: str | Path, *, doc_id: str | None, backend: LLMBackend | None,
    doc_type: str | None, reference_name: str | None, save_images: bool,
    content: bytes | None, masked_copy: bool,
) -> ExtractedDocument:
    backend = backend or get_backend()
    pdf_path = Path(pdf_path)
    started = time.perf_counter()

    ingested = ingest_pdf(
        pdf_path, doc_id=doc_id, save_images=save_images, content=content,
        masked_copy=masked_copy,
    )
    prompt = load_prompt(EXTRACT_PROMPT)

    out = ExtractedDocument(
        doc_id=ingested.doc_id,
        source_path=ingested.source_path,
        source_sha256=ingested.source_sha256,
        doc_type=UNKNOWN_TYPE,
        pages=ingested.page_signals(),
        mode=backend.name,
        model=backend.model,
        prompt_version=prompt.id,
        git_sha=git_sha(),
        errors=list(ingested.errors),
        aadhaar_checksum_valid=ingested.aadhaar_checksum_valid,
    )

    # --- classify ---
    if doc_type:
        out.doc_type, out.classified_by, out.classifier_confidence = doc_type, "forced", 1.0
    else:
        result = classify(ingested.full_text, backend=backend)
        out.doc_type = result.doc_type
        out.classified_by = result.method
        out.classifier_confidence = result.confidence

    if out.doc_type not in DOC_TYPES:
        out.doc_type_label = "Unknown"
        out.errors.append("document type could not be determined; no schema applied")
        out.latency_s = round(time.perf_counter() - started, 3)
        return score_document(out)

    out.doc_type_label = spec(out.doc_type).label

    # --- extract ---
    text = ingested.full_text
    if not text.strip():
        out.errors.append("no text could be read from this document")
        out.latency_s = round(time.perf_counter() - started, 3)
        return score_document(out)

    rendered = prompt.render(
        doc_type_label=out.doc_type_label,
        field_instructions=field_instructions(out.doc_type),
        document_text=text,
    )
    schema = extraction_json_schema(out.doc_type)
    response = backend.generate_json(rendered, schema, cache_key_extra=out.doc_type)

    out.prompt_tokens = response.prompt_tokens
    out.completion_tokens = response.completion_tokens
    out.cache_hit = response.cache_hit
    out.model_latency_s = round(response.latency_s, 3)
    if not response.ok:
        out.errors.append(f"extraction failed: {response.error}")
    payload = response.parsed or {}

    fields: list[ExtractedField] = []
    for f in spec(out.doc_type).fields:
        fields.append(_coerce_field(f.name, payload.get(f.name), out.doc_type, ingested))
    out.fields = fields

    # --- validate and score ---
    run_validators(out.fields, spec(out.doc_type), reference_name=reference_name)
    for f in out.fields:
        # A message can quote the value with its spaces removed, which makes twelve digits
        # that were harmless in the field look like a number to the guard below.
        f.validation_message = redact_aadhaar_in_text(f.validation_message)
    score_document(out)

    out.latency_s = round(time.perf_counter() - started, 3)
    log.info(
        "%s type=%s conf=%.2f review=%s ocr=%s cache=%s %.1fs",
        out.doc_id, out.doc_type, out.document_confidence, out.requires_review,
        any(p.used_ocr for p in out.pages), out.cache_hit, out.latency_s,
    )
    return out
