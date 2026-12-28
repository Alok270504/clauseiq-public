"""Append-only audit log with a tamper-evident hash chain.

Record retention under the RBI KYC directions makes the audit trail part of the regulated
record, not metadata about it: who verified a value, what it was before and after, when,
and why. So the log is protected two ways rather than one.

**Append-only** is enforced in the database, not in application code. SQLite triggers abort
any UPDATE or DELETE against the log. A future code path that tries to rewrite history
fails loudly instead of succeeding quietly, which is the only version of this guarantee
worth having.

**Tamper-evident** comes from the hash chain. Each row stores the hash of the previous row
and a hash over its own contents including that link, so altering or removing any row
breaks verification from that point on. Triggers stop writes through this connection;
the chain detects edits made by going around it, such as with the sqlite3 CLI.

The review queue lives in a separate, deliberately mutable table. A document's review
status changes over time and that is correct; the log of *how* it changed is what must not.

**No decision without an entry** is enforced the same way. A trigger rejects a document
being approved or escalated unless the audit entry for that decision was written first, in
the same transaction.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import assert_no_full_aadhaar

log = get_logger("clauseiq.audit")

GENESIS_HASH = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL,
    actor       TEXT    NOT NULL,
    action      TEXT    NOT NULL,
    doc_id      TEXT,
    field_name  TEXT,
    old_value   TEXT,
    new_value   TEXT,
    reason      TEXT,
    payload     TEXT    NOT NULL DEFAULT '{}',
    prev_hash   TEXT    NOT NULL,
    row_hash    TEXT    NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_log(doc_id);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);

-- Append-only, enforced by the database rather than by convention.
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not permitted');
END;

CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not permitted');
END;

-- Mutable by design: a document's review state changes, and should.
CREATE TABLE IF NOT EXISTS review_queue (
    doc_id              TEXT PRIMARY KEY,
    doc_type            TEXT NOT NULL,
    document_confidence REAL NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending',
    review_reasons      TEXT NOT NULL DEFAULT '[]',
    artifact            TEXT NOT NULL DEFAULT '{}',
    created_ts          TEXT NOT NULL,
    updated_ts          TEXT NOT NULL,
    reviewer            TEXT
);

CREATE INDEX IF NOT EXISTS idx_queue_status ON review_queue(status);

-- A decision cannot be saved unless its audit entry is the newest row in the log.
CREATE TRIGGER IF NOT EXISTS review_decision_needs_audit_entry
BEFORE UPDATE OF status ON review_queue
WHEN NEW.status IN ('approved', 'escalated') AND NOT EXISTS (
    SELECT 1 FROM audit_log
    WHERE id = (SELECT MAX(id) FROM audit_log)
      AND action = NEW.status AND doc_id = NEW.doc_id AND ts = NEW.updated_ts
)
BEGIN
    SELECT RAISE(ABORT, 'a review decision needs its audit entry first');
END;
"""


@dataclass
class AuditEntry:
    id: int
    ts: str
    actor: str
    action: str
    doc_id: str | None
    field_name: str | None
    old_value: str | None
    new_value: str | None
    reason: str | None
    payload: dict[str, Any] = field(default_factory=dict)
    prev_hash: str = ""
    row_hash: str = ""


def db_path() -> Path:
    return load_config().path_for("db")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the database with foreign keys and row access by name."""
    target = Path(path) if path else db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection | None = None) -> sqlite3.Connection:
    """Create tables and triggers. Idempotent."""
    own = conn is None
    conn = conn or connect()
    conn.executescript(_SCHEMA)
    conn.commit()
    if own:
        log.debug("initialised database at %s", db_path())
    return conn


def _row_hash(
    *, ts: str, actor: str, action: str, doc_id: str | None, field_name: str | None,
    old_value: str | None, new_value: str | None, reason: str | None,
    payload: str, prev_hash: str,
) -> str:
    """Hash over the row's contents and its link to the previous row."""
    canonical = json.dumps(
        {
            "ts": ts, "actor": actor, "action": action, "doc_id": doc_id,
            "field_name": field_name, "old_value": old_value, "new_value": new_value,
            "reason": reason, "payload": payload, "prev_hash": prev_hash,
        },
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def last_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    return row["row_hash"] if row else GENESIS_HASH


def append(
    action: str,
    *,
    actor: str,
    doc_id: str | None = None,
    field_name: str | None = None,
    old_value: str | None = None,
    new_value: str | None = None,
    reason: str | None = None,
    payload: dict[str, Any] | None = None,
    conn: sqlite3.Connection | None = None,
    commit: bool = True,
) -> AuditEntry:
    """Append one entry and return it.

    With ``commit=False`` the entry joins the caller's transaction, so that it and the
    change it records are saved together or not at all.

    Every override of an extracted value goes through here, which is what makes the
    reviewer-correction data capture for the self-improving-extraction roadmap item a
    by-product of the audit requirement rather than extra instrumentation.
    """
    own = conn is None
    conn = conn or init_db()
    try:
        payload = payload or {}
        # The audit log is an output surface like any other, and the one that cannot be
        # cleaned up afterwards, so every column is checked.
        assert_no_full_aadhaar(
            {"actor": actor, "doc_id": doc_id, "field": field_name, "old": old_value,
             "new": new_value, "reason": reason, "payload": payload},
            context=f"audit entry {action}",
        )
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        prev = last_hash(conn)
        digest = _row_hash(
            ts=ts, actor=actor, action=action, doc_id=doc_id, field_name=field_name,
            old_value=old_value, new_value=new_value, reason=reason,
            payload=payload_json, prev_hash=prev,
        )
        cur = conn.execute(
            "INSERT INTO audit_log (ts, actor, action, doc_id, field_name, old_value, "
            "new_value, reason, payload, prev_hash, row_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, actor, action, doc_id, field_name, old_value, new_value, reason,
             payload_json, prev, digest),
        )
        if commit:
            conn.commit()
        return AuditEntry(
            id=int(cur.lastrowid), ts=ts, actor=actor, action=action, doc_id=doc_id,
            field_name=field_name, old_value=old_value, new_value=new_value,
            reason=reason, payload=payload, prev_hash=prev, row_hash=digest,
        )
    finally:
        if own:
            conn.close()


def read_entries(
    *, doc_id: str | None = None, limit: int = 500,
    conn: sqlite3.Connection | None = None,
) -> list[AuditEntry]:
    own = conn is None
    conn = conn or init_db()
    try:
        if doc_id:
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE doc_id = ? ORDER BY id DESC LIMIT ?",
                (doc_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            AuditEntry(
                id=r["id"], ts=r["ts"], actor=r["actor"], action=r["action"],
                doc_id=r["doc_id"], field_name=r["field_name"],
                old_value=r["old_value"], new_value=r["new_value"], reason=r["reason"],
                payload=json.loads(r["payload"] or "{}"),
                prev_hash=r["prev_hash"], row_hash=r["row_hash"],
            )
            for r in rows
        ]
    finally:
        if own:
            conn.close()


def verify_chain(conn: sqlite3.Connection | None = None) -> tuple[bool, str]:
    """Recompute the chain from the genesis hash.

    Returns ``(ok, message)``. Detects edits made by bypassing the triggers, for instance
    through the sqlite3 CLI, which is the threat the triggers alone cannot address.
    """
    own = conn is None
    conn = conn or init_db()
    try:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id ASC").fetchall()
        expected_prev = GENESIS_HASH
        for r in rows:
            if r["prev_hash"] != expected_prev:
                return False, (
                    f"chain broken at row {r['id']}: prev_hash is {r['prev_hash'][:12]}..., "
                    f"expected {expected_prev[:12]}... (a row was altered or removed)"
                )
            recomputed = _row_hash(
                ts=r["ts"], actor=r["actor"], action=r["action"], doc_id=r["doc_id"],
                field_name=r["field_name"], old_value=r["old_value"],
                new_value=r["new_value"], reason=r["reason"],
                payload=r["payload"], prev_hash=r["prev_hash"],
            )
            if recomputed != r["row_hash"]:
                return False, (
                    f"row {r['id']} does not match its own hash; its contents were altered"
                )
            expected_prev = r["row_hash"]
        return True, f"chain verified over {len(rows)} entr{'y' if len(rows) == 1 else 'ies'}"
    finally:
        if own:
            conn.close()
