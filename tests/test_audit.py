"""The audit log's two guarantees: append-only, and tamper-evident."""

from __future__ import annotations

import sqlite3

import pytest

from clauseiq.audit.log import GENESIS_HASH, append, last_hash, read_entries, verify_chain


class TestAppend:
    def test_first_entry_links_to_genesis(self, temp_db):
        entry = append("extracted", actor="pipeline", doc_id="d1", conn=temp_db)
        assert entry.prev_hash == GENESIS_HASH
        assert len(entry.row_hash) == 64

    def test_entries_chain_together(self, temp_db):
        first = append("extracted", actor="p", doc_id="d1", conn=temp_db)
        second = append("approved", actor="r", doc_id="d1", conn=temp_db)
        assert second.prev_hash == first.row_hash
        assert last_hash(temp_db) == second.row_hash

    def test_reads_back_newest_first(self, temp_db):
        append("a", actor="x", doc_id="d1", conn=temp_db)
        append("b", actor="x", doc_id="d1", conn=temp_db)
        entries = read_entries(conn=temp_db)
        assert [e.action for e in entries] == ["b", "a"]

    def test_filters_by_document(self, temp_db):
        append("a", actor="x", doc_id="d1", conn=temp_db)
        append("a", actor="x", doc_id="d2", conn=temp_db)
        assert len(read_entries(doc_id="d1", conn=temp_db)) == 1

    def test_refuses_to_record_an_unmasked_aadhaar(self, temp_db):
        with pytest.raises(ValueError, match="unmasked Aadhaar"):
            append("override", actor="r", doc_id="d1",
                   new_value="123456789010", conn=temp_db)


    @pytest.mark.parametrize("column", ["actor", "doc_id", "reason", "old_value"])
    def test_every_column_is_checked(self, temp_db, column):
        entry = {"actor": "r", "doc_id": "d1", column: "1234 5678 9010"}
        with pytest.raises(ValueError, match="unmasked Aadhaar"):
            append("override", conn=temp_db, **entry)
        assert read_entries(conn=temp_db) == []


class TestAppendOnly:
    """Enforced by the database, not by convention, so no future code path can bypass it."""

    def test_update_is_rejected(self, temp_db):
        append("extracted", actor="p", doc_id="d1", conn=temp_db)
        with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError)):
            temp_db.execute("UPDATE audit_log SET actor='forged' WHERE id=1")
            temp_db.commit()

    def test_delete_is_rejected(self, temp_db):
        append("extracted", actor="p", doc_id="d1", conn=temp_db)
        with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError)):
            temp_db.execute("DELETE FROM audit_log WHERE id=1")
            temp_db.commit()

    def test_the_row_survives_a_rejected_update(self, temp_db):
        append("extracted", actor="pipeline", doc_id="d1", conn=temp_db)
        try:
            temp_db.execute("UPDATE audit_log SET actor='forged'")
            temp_db.commit()
        except (sqlite3.IntegrityError, sqlite3.OperationalError):
            temp_db.rollback()
        assert read_entries(conn=temp_db)[0].actor == "pipeline"


class TestChainVerification:
    def test_clean_chain_verifies(self, temp_db):
        for i in range(4):
            append("extracted", actor="p", doc_id=f"d{i}", conn=temp_db)
        ok, message = verify_chain(conn=temp_db)
        assert ok, message
        assert "4 entries" in message

    def test_empty_chain_verifies(self, temp_db):
        ok, _ = verify_chain(conn=temp_db)
        assert ok

    def test_detects_an_edit_that_bypassed_the_triggers(self, temp_db):
        """The threat the triggers alone cannot address: the sqlite3 CLI."""
        append("extracted", actor="p", doc_id="d1", conn=temp_db)
        append("override", actor="r", doc_id="d1", old_value="A", new_value="B",
               conn=temp_db)
        temp_db.execute("DROP TRIGGER audit_log_no_update")
        temp_db.execute("UPDATE audit_log SET new_value='tampered' WHERE id=2")
        temp_db.commit()
        ok, message = verify_chain(conn=temp_db)
        assert not ok
        assert "row 2" in message

    def test_detects_a_removed_row(self, temp_db):
        for i in range(3):
            append("extracted", actor="p", doc_id=f"d{i}", conn=temp_db)
        temp_db.execute("DROP TRIGGER audit_log_no_delete")
        temp_db.execute("DELETE FROM audit_log WHERE id=2")
        temp_db.commit()
        ok, message = verify_chain(conn=temp_db)
        assert not ok
        assert "chain broken" in message
