"""Append-only, hash-chained audit log."""

from clauseiq.audit.log import (
    AuditEntry, append, connect, init_db, read_entries, verify_chain,
)

__all__ = ["AuditEntry", "append", "connect", "init_db", "read_entries", "verify_chain"]
