"""The review queue, and the audit trail it leaves behind."""

from __future__ import annotations

import sqlite3

import pytest

from clauseiq.audit.log import read_entries, verify_chain
from clauseiq.review import (
    STATUS_APPROVED, STATUS_AUTO, STATUS_ESCALATED, STATUS_PENDING, approve, enqueue,
    escalate, get_item, list_queue, override_field, stats,
)
from clauseiq.schemas import ExtractedDocument, ExtractedField


def make_doc(doc_id="d1", requires_review=True) -> ExtractedDocument:
    return ExtractedDocument(
        doc_id=doc_id, source_path=f"{doc_id}.pdf", doc_type="kyc_pan",
        doc_type_label="PAN Card", model="test-model", prompt_version="extract_v1@1",
        document_confidence=0.55 if requires_review else 0.95,
        requires_review=requires_review,
        review_reasons=["pan_number: PAN does not match AAAAA9999A"] if requires_review else [],
        fields=[
            ExtractedField(name="full_name", value="Advik Maharaj", kind="name",
                           confidence=0.9, llm_confidence=0.9),
            ExtractedField(name="pan_number", value="ABCXE1234F", kind="pan",
                           confidence=0.4, llm_confidence=0.8,
                           validation_status="fail",
                           validation_message="PAN 4th character 'X' is not known"),
        ],
    )


class TestEnqueue:
    def test_low_confidence_lands_pending(self, temp_db):
        item = enqueue(make_doc(), conn=temp_db)
        assert item.status == STATUS_PENDING

    def test_confident_document_is_auto_approved(self, temp_db):
        item = enqueue(make_doc(requires_review=False), conn=temp_db)
        assert item.status == STATUS_AUTO

    def test_enqueue_writes_an_audit_entry(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        entries = read_entries(doc_id="d1", conn=temp_db)
        assert any(e.action == "extracted" for e in entries)
        payload = entries[0].payload
        assert payload["model"] == "test-model"
        assert payload["routed_to"] == STATUS_PENDING

    def test_re_enqueue_replaces_rather_than_duplicates(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        enqueue(make_doc(), conn=temp_db)
        assert len(list_queue(conn=temp_db)) == 1

    def test_queue_is_ordered_by_lowest_confidence_first(self, temp_db):
        enqueue(make_doc("low"), conn=temp_db)
        enqueue(make_doc("high", requires_review=False), conn=temp_db)
        assert [i.doc_id for i in list_queue(conn=temp_db)] == ["low", "high"]


class TestOverride:
    def test_override_updates_the_value(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        item = override_field("d1", "pan_number", "ABCPE1234F",
                              actor="reviewer:asha", reason="misread 4th character",
                              conn=temp_db)
        field = next(f for f in item.artifact["fields"] if f["name"] == "pan_number")
        assert field["value"] == "ABCPE1234F"
        assert field["confidence"] == 1.0
        assert field["overridden"] is True

    def test_override_preserves_the_original_model_output(self, temp_db):
        """Needed for the audit trail, and it is the training signal too."""
        enqueue(make_doc(), conn=temp_db)
        item = override_field("d1", "pan_number", "ABCPE1234F",
                              actor="r", reason="fix", conn=temp_db)
        field = next(f for f in item.artifact["fields"] if f["name"] == "pan_number")
        assert field["original_value"] == "ABCXE1234F"

    def test_override_requires_a_reason(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        with pytest.raises(ValueError, match="reason"):
            override_field("d1", "pan_number", "X", actor="r", reason="  ", conn=temp_db)

    def test_override_records_before_and_after(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        override_field("d1", "pan_number", "ABCPE1234F", actor="reviewer:asha",
                       reason="misread", conn=temp_db)
        entry = next(e for e in read_entries(doc_id="d1", conn=temp_db)
                     if e.action == "override")
        assert entry.old_value == "ABCXE1234F"
        assert entry.new_value == "ABCPE1234F"
        assert entry.reason == "misread"
        assert entry.actor == "reviewer:asha"
        assert entry.payload["llm_confidence"] == 0.8

    def test_unknown_field_raises(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        with pytest.raises(KeyError):
            override_field("d1", "nope", "x", actor="r", reason="y", conn=temp_db)

    def test_unknown_document_raises(self, temp_db):
        with pytest.raises(KeyError):
            override_field("nope", "pan_number", "x", actor="r", reason="y", conn=temp_db)


class TestDecisions:
    def test_approve_sets_status_and_logs(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        item = approve("d1", actor="reviewer:asha", reason="verified", conn=temp_db)
        assert item.status == STATUS_APPROVED
        assert item.reviewer == "reviewer:asha"
        assert any(e.action == STATUS_APPROVED
                   for e in read_entries(doc_id="d1", conn=temp_db))

    def test_escalate_requires_a_reason(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        with pytest.raises(ValueError, match="reason"):
            escalate("d1", actor="r", reason="", conn=temp_db)

    def test_escalate_records_the_reason(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        item = escalate("d1", actor="r", reason="Suspected forgery", conn=temp_db)
        assert item.status == STATUS_ESCALATED
        entry = next(e for e in read_entries(doc_id="d1", conn=temp_db)
                     if e.action == STATUS_ESCALATED)
        assert "forgery" in (entry.reason or "")

    def test_stats_count_by_status(self, temp_db):
        enqueue(make_doc("a"), conn=temp_db)
        enqueue(make_doc("b", requires_review=False), conn=temp_db)
        s = stats(conn=temp_db)
        assert s[STATUS_PENDING] == 1 and s[STATUS_AUTO] == 1 and s["total"] == 2

    def test_a_full_review_cycle_leaves_a_verifiable_chain(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        override_field("d1", "pan_number", "ABCPE1234F", actor="r",
                       reason="misread", conn=temp_db)
        approve("d1", actor="r", conn=temp_db)
        ok, message = verify_chain(conn=temp_db)
        assert ok, message
        assert get_item("d1", conn=temp_db).status == STATUS_APPROVED


FULL_NUMBER = "1234 5678 9010"          # starts with 1, so it cannot be a real one


class TestNoDecisionWithoutAnAuditEntry:
    """An approval used to be saved first and logged second.

    With a full Aadhaar number in the reason the log refused its half, which left an
    approved document and no record of who approved it, or why.
    """

    def _entries(self, conn, action):
        return [e for e in read_entries(doc_id="d1", conn=conn) if e.action == action]

    @pytest.mark.parametrize("decide,status", [
        (approve, STATUS_APPROVED), (escalate, STATUS_ESCALATED),
    ])
    def test_a_number_in_the_reason_is_masked_and_the_decision_is_logged(
        self, temp_db, decide, status
    ):
        enqueue(make_doc(), conn=temp_db)
        item = decide("d1", actor=f"reviewer:{FULL_NUMBER}",
                      reason=f"checked {FULL_NUMBER} against the card", conn=temp_db)
        assert item.status == status
        assert item.reviewer == "reviewer:XXXX XXXX 9010"
        [entry] = self._entries(temp_db, status)
        assert entry.reason == "checked XXXX XXXX 9010 against the card"
        assert entry.actor == "reviewer:XXXX XXXX 9010"

    def test_an_override_is_masked_and_logged_too(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        override_field("d1", "pan_number", "ABCPE1234F", actor="r",
                       reason=f"card says {FULL_NUMBER}", conn=temp_db)
        [entry] = self._entries(temp_db, "override")
        assert entry.reason == "card says XXXX XXXX 9010"

    @pytest.mark.parametrize("typed", [
        FULL_NUMBER, "123 456 789 010", "123456 789010", "1234 5678 90 10", "123456789010",
    ])
    def test_a_number_typed_any_way_is_masked(self, temp_db, typed):
        """The audit log is append-only, so a number that gets in can never be taken out."""
        doc = make_doc()
        doc.fields.append(ExtractedField(name="aadhaar_number", value="X", kind="aadhaar"))
        enqueue(doc, conn=temp_db)
        override_field("d1", "aadhaar_number", typed, actor=f"reviewer:asha {typed}",
                       reason=f"card says {typed}", conn=temp_db)
        [entry] = self._entries(temp_db, "override")
        assert entry.new_value == "XXXX XXXX 9010"
        assert entry.reason == "card says XXXX XXXX 9010"
        assert entry.actor == "reviewer:asha XXXX XXXX 9010"

    def test_a_document_never_misses_the_queue_over_its_own_reasons(self, temp_db):
        """The log refused the entry, the failure was only logged, and nobody was told."""
        doc = make_doc()
        doc.review_reasons = ["the name does not match the Aadhaar", "123 456 789 010 is too long"]
        assert enqueue(doc, actor=f"agent {FULL_NUMBER}", conn=temp_db).status == STATUS_PENDING
        [entry] = self._entries(temp_db, "extracted")
        assert "XXXX" in entry.reason and entry.actor == "agent XXXX XXXX 9010"

    def test_nothing_is_saved_when_the_audit_entry_fails(self, temp_db, monkeypatch):
        from clauseiq.review import queue

        enqueue(make_doc(), conn=temp_db)
        before = get_item("d1", conn=temp_db)

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(queue, "append", broken)
        for change in (
            lambda: approve("d1", actor="r", conn=temp_db),
            lambda: escalate("d1", actor="r", reason="forgery", conn=temp_db),
            lambda: override_field("d1", "pan_number", "X", actor="r", reason="y", conn=temp_db),
            lambda: enqueue(make_doc("d2"), conn=temp_db),
        ):
            with pytest.raises(sqlite3.OperationalError):
                change()
        assert get_item("d1", conn=temp_db) == before
        assert get_item("d2", conn=temp_db) is None

    def test_no_entry_is_left_behind_when_the_decision_fails(self, temp_db):
        enqueue(make_doc(), conn=temp_db)
        temp_db.execute("CREATE TRIGGER full_disk BEFORE UPDATE ON review_queue "
                        "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
        with pytest.raises(sqlite3.IntegrityError, match="disk full"):
            approve("d1", actor="r", conn=temp_db)
        assert self._entries(temp_db, STATUS_APPROVED) == []
        assert verify_chain(conn=temp_db)[0]

    @pytest.mark.parametrize("status", [STATUS_APPROVED, STATUS_ESCALATED])
    def test_the_database_itself_refuses_an_unlogged_decision(self, temp_db, status):
        """Enforced by a trigger, so a future code path cannot get it wrong either."""
        enqueue(make_doc(), conn=temp_db)
        with pytest.raises(sqlite3.IntegrityError, match="needs its audit entry"):
            temp_db.execute("UPDATE review_queue SET status = ?, updated_ts = 'now'", (status,))
        temp_db.rollback()
        assert get_item("d1", conn=temp_db).status == STATUS_PENDING
