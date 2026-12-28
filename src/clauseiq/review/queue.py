"""The human review queue.

Documents land here when a hard rule fails or the score is below the threshold. On the
evaluation corpus every one was sent by a hard rule.
Every reviewer action writes to the append-only audit log, and the queue table itself is
only a mutable projection of that history: the queue says where a document is now, the log
says how it got there.

Every override captures the original model output alongside the correction and the
document context. That is required for the audit trail, and it is simultaneously exactly
the training signal the self-improving-extraction roadmap item needs, which is why that
item needs no extra instrumentation.

Each change and its audit entry are one transaction. They used to be two, so an approval
whose reason held a full Aadhaar number was saved and then refused by the audit log, leaving
an approved document with no record of who approved it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from clauseiq.audit.log import append, init_db
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import assert_no_full_aadhaar, mask_aadhaar, redact_aadhaar_in_text
from clauseiq.schemas import ExtractedDocument

log = get_logger("clauseiq.review")

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_ESCALATED = "escalated"
STATUS_AUTO = "auto_approved"
STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_ESCALATED, STATUS_AUTO)


@dataclass
class QueueItem:
    doc_id: str
    doc_type: str
    document_confidence: float
    status: str
    review_reasons: list[str] = field(default_factory=list)
    artifact: dict[str, Any] = field(default_factory=dict)
    created_ts: str = ""
    updated_ts: str = ""
    reviewer: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _all_or_nothing(conn: sqlite3.Connection) -> Iterator[None]:
    """Save everything done in the block, or none of it.

    The write lock is taken up front, so no other process can add an audit entry between
    reading the last hash and writing the next one.
    """
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        yield


def _comment(text: str | None) -> str | None:
    """Mask a name or a reason. People type numbers any way they like, and the audit log
    keeps what they typed for good, so this looks for oddly grouped ones as well."""
    return redact_aadhaar_in_text(text, loose=True)


def _row_to_item(row: sqlite3.Row) -> QueueItem:
    return QueueItem(
        doc_id=row["doc_id"], doc_type=row["doc_type"],
        document_confidence=float(row["document_confidence"]), status=row["status"],
        review_reasons=json.loads(row["review_reasons"] or "[]"),
        artifact=json.loads(row["artifact"] or "{}"),
        created_ts=row["created_ts"], updated_ts=row["updated_ts"],
        reviewer=row["reviewer"],
    )


def enqueue(
    doc: ExtractedDocument, *, actor: str = "pipeline",
    conn: sqlite3.Connection | None = None,
) -> QueueItem:
    """Record an extraction result and its routing decision."""
    own = conn is None
    conn = conn or init_db()
    try:
        artifact = doc.as_dict()
        assert_no_full_aadhaar(artifact, context=f"review queue {doc.doc_id}")
        status = STATUS_PENDING if doc.requires_review else STATUS_AUTO
        now = _now()
        with _all_or_nothing(conn):
            append(
                "extracted", actor=_comment(actor), doc_id=doc.doc_id, conn=conn, commit=False,
                # Masked again once joined: "Aadhaar" at the end of one reason and digits at
                # the start of the next can read as a number, and the log would refuse it.
                reason=redact_aadhaar_in_text("; ".join(doc.review_reasons)) or None,
                payload={
                    "doc_type": doc.doc_type,
                    "document_confidence": doc.document_confidence,
                    "requires_review": doc.requires_review,
                    "routed_to": status,
                    "model": doc.model, "mode": doc.mode,
                    "prompt_version": doc.prompt_version, "git_sha": doc.git_sha,
                    "latency_s": doc.latency_s, "source_sha256": doc.source_sha256,
                    "used_ocr": any(p.used_ocr for p in doc.pages),
                    # Which fields no longer hold the model's own answer. The answer itself is
                    # in the artifact, so that a name is not copied here, where it is permanent.
                    "changed_by_rule": {
                        f.name: f.changed_by_rule for f in doc.fields if f.changed_by_rule
                    },
                },
            )
            conn.execute(
                "INSERT INTO review_queue (doc_id, doc_type, document_confidence, status, "
                "review_reasons, artifact, created_ts, updated_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(doc_id) DO UPDATE SET "
                "  doc_type=excluded.doc_type, "
                "  document_confidence=excluded.document_confidence, "
                "  status=excluded.status, review_reasons=excluded.review_reasons, "
                "  artifact=excluded.artifact, updated_ts=excluded.updated_ts",
                (doc.doc_id, doc.doc_type, doc.document_confidence, status,
                 json.dumps(doc.review_reasons), json.dumps(artifact), now, now),
            )
        return get_item(doc.doc_id, conn=conn)   # type: ignore[return-value]
    finally:
        if own:
            conn.close()


def get_item(doc_id: str, *, conn: sqlite3.Connection | None = None) -> QueueItem | None:
    own = conn is None
    conn = conn or init_db()
    try:
        row = conn.execute(
            "SELECT * FROM review_queue WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        return _row_to_item(row) if row else None
    finally:
        if own:
            conn.close()


def list_queue(
    *, status: str | None = None, limit: int = 500,
    conn: sqlite3.Connection | None = None,
) -> list[QueueItem]:
    own = conn is None
    conn = conn or init_db()
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM review_queue WHERE status = ? "
                "ORDER BY document_confidence ASC LIMIT ?", (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM review_queue ORDER BY document_confidence ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_row_to_item(r) for r in rows]
    finally:
        if own:
            conn.close()


def override_field(
    doc_id: str, field_name: str, new_value: str | None, *, actor: str, reason: str,
    conn: sqlite3.Connection | None = None,
) -> QueueItem:
    """Correct one extracted field, recording the full before-and-after.

    The reason is mandatory. An override without one is unreviewable later, and the
    reason is also the label that makes the correction useful as training signal.
    """
    if not reason or not reason.strip():
        raise ValueError("an override requires a reason")
    # A reviewer explaining a decision may well quote the number they were looking at.
    reason, actor = _comment(reason), _comment(actor)

    own = conn is None
    conn = conn or init_db()
    try:
        item = get_item(doc_id, conn=conn)
        if item is None:
            raise KeyError(f"document {doc_id!r} is not in the queue")

        artifact = item.artifact
        fields = artifact.get("fields", [])
        target = next((f for f in fields if f.get("name") == field_name), None)
        if target is None:
            raise KeyError(f"{doc_id!r} has no field named {field_name!r}")

        if target.get("kind") == "aadhaar":
            new_value = mask_aadhaar(new_value)
        old_value = target.get("value")
        target["value"] = new_value
        target["validation_status"] = "pass"
        target["validation_message"] = f"corrected by {actor}"
        # A human-confirmed value is the most reliable signal available, so it is
        # recorded as certain. The audit trail preserves what the model actually said.
        target["confidence"] = 1.0
        target["llm_confidence"] = float(target.get("llm_confidence", 0.0))
        target["overridden"] = True
        # The model's own words, which are not the old value if a rule had changed them.
        target["original_value"] = target.get("model_value") or old_value

        assert_no_full_aadhaar(artifact, context=f"override {doc_id}.{field_name}")
        with _all_or_nothing(conn):
            append(
                "override", actor=actor, doc_id=doc_id, field_name=field_name,
                old_value=None if old_value is None else str(old_value),
                new_value=None if new_value is None else str(new_value),
                reason=reason, conn=conn, commit=False,
                payload={
                    # Captured for the self-improving-extraction roadmap item: the model's
                    # own output, its stated confidence, and the evidence it cited.
                    "model": artifact.get("model"),
                    "prompt_version": artifact.get("prompt_version"),
                    "doc_type": artifact.get("doc_type"),
                    "llm_confidence": target.get("llm_confidence"),
                    # Set only when a rule had changed the model's answer before this.
                    "model_value": target.get("model_value"),
                    "changed_by_rule": target.get("changed_by_rule"),
                    "source_page": target.get("source_page"),
                    "source_span": target.get("source_span"),
                    "ocr_quality": target.get("ocr_quality"),
                },
            )
            conn.execute(
                "UPDATE review_queue SET artifact = ?, updated_ts = ?, reviewer = ? "
                "WHERE doc_id = ?",
                (json.dumps(artifact), _now(), actor, doc_id),
            )
        return get_item(doc_id, conn=conn)       # type: ignore[return-value]
    finally:
        if own:
            conn.close()


def _set_status(
    doc_id: str, status: str, *, actor: str, reason: str | None,
    conn: sqlite3.Connection | None,
) -> QueueItem:
    """Record a decision. The audit entry comes first, because a trigger insists on it."""
    reason, actor = _comment(reason), _comment(actor)
    own = conn is None
    conn = conn or init_db()
    try:
        if get_item(doc_id, conn=conn) is None:
            raise KeyError(f"document {doc_id!r} is not in the queue")
        with _all_or_nothing(conn):
            entry = append(
                status, actor=actor, doc_id=doc_id, reason=reason, conn=conn, commit=False
            )
            conn.execute(
                "UPDATE review_queue SET status = ?, updated_ts = ?, reviewer = ? "
                "WHERE doc_id = ?", (status, entry.ts, actor, doc_id),
            )
        return get_item(doc_id, conn=conn)       # type: ignore[return-value]
    finally:
        if own:
            conn.close()


def approve(
    doc_id: str, *, actor: str, reason: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> QueueItem:
    return _set_status(doc_id, STATUS_APPROVED, actor=actor, reason=reason, conn=conn)


def escalate(
    doc_id: str, *, actor: str, reason: str, conn: sqlite3.Connection | None = None,
) -> QueueItem:
    """Escalate. A reason is mandatory: an unexplained escalation cannot be actioned."""
    if not reason or not reason.strip():
        raise ValueError("an escalation requires a reason")
    return _set_status(doc_id, STATUS_ESCALATED, actor=actor, reason=reason, conn=conn)


def stats(*, conn: sqlite3.Connection | None = None) -> dict[str, int]:
    own = conn is None
    conn = conn or init_db()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM review_queue GROUP BY status"
        ).fetchall()
        out = {s: 0 for s in STATUSES}
        for r in rows:
            out[r["status"]] = int(r["n"])
        out["total"] = sum(out[s] for s in STATUSES)
        return out
    finally:
        if own:
            conn.close()
