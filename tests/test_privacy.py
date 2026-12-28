"""Aadhaar minimisation. A failure here is a real privacy leak, not a flaky test.

Every number in this suite starts with 0 or 1. UIDAI issues none that do, so no test number
can belong to a real person, even though most of them pass the checksum.
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
from pathlib import Path

import pytest

from clauseiq import verhoeff
from clauseiq.privacy import (
    assert_no_full_aadhaar, digits_only, find_aadhaar, find_aadhaar_like, last4,
    mask_aadhaar, mask_in_name, redact_aadhaar_in_text, safe_name, scan_for_leaks,
)
from clauseiq.validate.rules import aadhaar_check_digit, is_valid_aadhaar


class TestMasking:
    def test_masks_compact_twelve_digits(self):
        assert mask_aadhaar("123456789010") == "XXXX XXXX 9010"

    def test_masks_grouped_form(self):
        assert mask_aadhaar("1234 5678 9010") == "XXXX XXXX 9010"

    def test_leaves_non_aadhaar_untouched(self):
        # Applied defensively to fields that may hold something else entirely.
        assert mask_aadhaar("ABCDE1234F") == "ABCDE1234F"
        assert mask_aadhaar(None) is None

    def test_sixteen_digit_number_is_not_an_aadhaar(self):
        # A card-style number must not be mangled by the Aadhaar rules.
        text = "Card 1234567890123456 on file"
        assert redact_aadhaar_in_text(text) == text

    def test_redacts_inside_free_text(self):
        out = redact_aadhaar_in_text("Aadhaar: 1234 5678 9010 verified")
        assert "1234" not in out
        assert "XXXX XXXX 9010" in out

    def test_last4(self):
        assert last4("123456789010") == "9010"
        assert last4("12") is None
        assert last4(None) is None


class TestLeakScanning:
    def test_finds_nested_leak(self):
        leaks = scan_for_leaks({"a": [{"b": "123456789010"}]})
        assert leaks and leaks[0][0] == "$.a[0].b"

    def test_clean_structure_has_no_leaks(self):
        assert scan_for_leaks({"aadhaar": "XXXX XXXX 9010", "pan": "ABCPE1234F"}) == []

    def test_assert_raises_on_leak(self):
        with pytest.raises(ValueError, match="unmasked Aadhaar"):
            assert_no_full_aadhaar({"v": "123456789010"}, context="unit test")

    def test_assert_passes_on_masked(self):
        assert_no_full_aadhaar({"v": "XXXX XXXX 9010"})


class TestVerhoeff:
    def test_generated_numbers_validate(self):
        for base in ("12345678901", "19999999999", "01234567890"):
            full = base + str(aadhaar_check_digit(base))
            assert is_valid_aadhaar(full), full

    def test_wrong_check_digit_fails(self):
        base = "12345678901"
        good = aadhaar_check_digit(base)
        bad = (good + 1) % 10
        assert not is_valid_aadhaar(base + str(bad))

    def test_rejects_wrong_length(self):
        assert not is_valid_aadhaar("1234")
        assert not is_valid_aadhaar("")


A, B, C = "1234", "5678", "9010"        # checksum-valid as a whole
NUMBER = A + B + C
VIRTUAL_ID = "1053 7294 6180 3322"      # 16 digits, with the same kind of checksum


class TestLayouts:
    """Every way a number is written must be masked, not only the tidy one.

    Each of these used to reach the model, and then the artifact, in full.
    """

    @pytest.mark.parametrize("text", [
        f"{A} {B}{C}", f"{A}{B} {C}",
        f"{A}\n{B}\n{C}", f"{A} \r\n{B}\r\n{C}", f"{A} {B}\n{C}",
        f"{A}  {B}  {C}", f"{A}\t{B}\t{C}", f"{A}\u00a0{B}\u00a0{C}",
        f"{A}.{B}.{C}", f"{A}/{B}/{C}", f"{A}_{B}_{C}", f"{A}\u2013{B}\u2013{C}",
        f"{A} - {B} - {C}", f"UID{NUMBER}", f"AadhaarNo{NUMBER}", f"No{A} {B} {C}DOB",
        " ".join(NUMBER), "|".join(NUMBER), " | ".join(NUMBER),
        "I234 5678 9O1O",                                   # OCR read 1 as I and 0 as O
    ])
    def test_masked_down_to_the_last_four(self, text):
        out = redact_aadhaar_in_text(text)
        assert "XXXX XXXX 9010" in out
        assert A not in digits_only(out) and B not in digits_only(out)
        assert find_aadhaar(out) == []

    @pytest.mark.parametrize("text", [
        f"DOB 02/02/1983 {A} {B} {C}", f"2026-10-05 {A} {B} {C}",
        f"Year of Birth : 1983 {A} {B} {C}", f"{A} {B} {C} 2025",
        f"Aadhaar XXXX XXXX XXXX {A} {B} {C}", f"XXXX XXXX 6502 {A} {B} {C}",
    ])
    def test_digits_printed_next_to_the_number_do_not_shift_the_mask(self, text):
        """A year in front used to be masked in place of the number's own last eight digits."""
        out = redact_aadhaar_in_text(text)
        assert "XXXX XXXX 9010" in out
        assert B not in digits_only(out)

    @pytest.mark.parametrize("beside", [
        "\n1800 300 1947", " 1800 300 1947",         # the helpline printed on every card
        "\n4521 5th Cross", " 4521 5th Cross",       # an address that starts with a house number
    ])
    def test_a_number_that_follows_does_not_replace_the_last_four(self, beside):
        """It did, and the document was approved with the wrong four digits on record."""
        assert redact_aadhaar_in_text(f"{A} {B} {C}{beside}") == f"XXXX XXXX 9010{beside}"

    @pytest.mark.parametrize("text,masked", [
        # The checksum fits two overlapping sets of groups, so the one left over is hidden.
        (f"{A} {B} {C} 2024", "XXXX XXXX 9010 XXXX"),
        # A year completes a set by chance, and the real number does not pass.
        (f"1983 {A} {B} 9011", "XXXX XXXX 5678 XXXX"),
    ])
    def test_only_four_digits_stay_when_the_number_cannot_be_singled_out(self, text, masked):
        assert redact_aadhaar_in_text(text) == masked

    @pytest.mark.parametrize("text", [
        f"Aadhaar {A[:3]} {A[3:]} {B} {C}", "Aadhaar 123 456 789 010",
        "Aadhaar 123456 789010", f"Aadhaar {A} {B}, {C}",
        "Aadhaar " + "\n".join(NUMBER),                      # boxes, on a rotated page
        "Aadhaar 1 |} 2 3 || 4 5 6 || 7 8 9} 0 |} 1 0",      # boxes, as OCR reads them
        f"Aadhaar {A}\u00ad{B}\u00ad{C}", f"Aadhaar {A}\u2212{B}\u2212{C}",
        f"Aadhaar {A}\u200b{B}\u200b{C}", f"Aadhaar {A} \u00b0{B} {C}",
    ])
    def test_odd_groupings_are_masked_on_text_that_mentions_aadhaar(self, text):
        assert redact_aadhaar_in_text(text) == "Aadhaar XXXX XXXX 9010"

    @pytest.mark.parametrize("text", [
        f"Aadhaar No{NUMBER}DOB02/02/1983",                 # an OCR engine that drops spaces
        f"Aadhaar No  Name\n{NUMBER}Ravi Kumar",            # one table cell runs into the next
        repr(f"Aadhaar:\n{NUMBER}"),                        # escaped, as in a log line
    ])
    def test_letters_touching_the_number(self, text):
        out = redact_aadhaar_in_text(text)
        assert "XXXX XXXX 9010" in out and find_aadhaar(out) == []

    def test_a_number_with_a_digit_missing_is_masked_and_still_rejected(self):
        from clauseiq.validate.rules import validate_aadhaar

        out = redact_aadhaar_in_text(f"Aadhaar {A} {B} {C[:3]}")
        assert out == "Aadhaar XXXXXXX 8901"
        assert mask_aadhaar(f"{A} {B} {C[:3]}") == "XXXXXXX 8901"
        result = validate_aadhaar("XXXXXXX 8901")
        assert result.status == "fail" and "11 digits" in result.message

    def test_virtual_id_shows_only_its_last_four(self):
        assert redact_aadhaar_in_text(f"VID : {VIRTUAL_ID}") == "VID : XXXX XXXX XXXX 3322"
        # It says nothing about the Aadhaar number, so it must not fail its checksum.
        assert [m.valid for m in find_aadhaar(VIRTUAL_ID)] == [None]

    @pytest.mark.parametrize("text", [
        "Mobile +91 98765 43210", "+919876543210", "A/c 98765432101",
        "Aadhaar enclosed. Mobile 91 98765 43210", "05/10/2026 12:30",
        "Aadhaar given. 10,00,000.00 2,000.00", "Policy POL/10/1234567 claim CLM2026000001",
        "Aadhaar XXXX XXXX 9010", "BOSS SOLO 1234",
        # Masked for a while, which put a false checksum failure on ordinary loans and claims.
        "Account No 5 0 1 0 0 1 2 3 4 5 6 7 8 9", "Loan Account Number : LN/2024/0001/2345",
        "Policy Number : 3001/2024/1234/5678", "Claim Number : 2026/0735/3240",
        "Month  Principal due\n6372\n6428\n6484", "Aadhaar enclosed. Ph 080-23456789",
        "Aadhaar seen. A/c 5 0 1 0 0 1 2 3 4 5 6 7 8 9", "20261005 1234",
        "id 00000000-0000-0000-0000-000000000000",
    ])
    def test_other_numbers_are_left_alone(self, text):
        assert redact_aadhaar_in_text(text) == text

    def test_random_surroundings_never_leave_a_number_showing(self):
        rng = random.Random(7)
        tokens = ["Aadhaar", "UID", "DOB", "Male", "2024", "1983", "XXXX XXXX", "12",
                  "560001", "9876543210", "02/02/1983", "-", "|", "O123", "+91"]
        for _ in range(4000):
            base = rng.choice("01") + "".join(rng.choice("0123456789") for _ in range(10))
            n = base + str(verhoeff.check_digit(base))
            number = rng.choice(["", " ", "-", "\n", "  ", " - "]).join((n[:4], n[4:8], n[8:]))
            words = [rng.choice(tokens) for _ in range(rng.randint(0, 6))]
            words.insert(rng.randint(0, len(words)), number)
            out = redact_aadhaar_in_text(rng.choice([" ", "\n"]).join(words))
            assert find_aadhaar(out) == []
            assert number not in out and n[:8] not in digits_only(out)


class TestNamesErrorsAndLogs:
    """File names, error messages and logs are outputs like any other."""

    @pytest.mark.parametrize("name", [
        f"scan_{NUMBER}", f"aadhaar{NUMBER}", f"{A} {B} {C}", f"{A}-{B}-{C}_front",
        "aadhaar 123 456 789 010", "Aadhaar-12345-6789-010", "scan 1 2 3 4 5 6 7 8 9 0 1 0",
    ])
    def test_a_number_in_a_file_name_is_masked(self, name):
        assert A + B not in digits_only(mask_in_name(name))
        assert "9010" in mask_in_name(name)
        assert scan_for_leaks(safe_name(name, b"%PDF")) == []

    def test_an_ordinary_name_is_unchanged(self):
        for name in ("kyc_pan_001", "Loan agreement (final)", "bill-2026-10-05",
                     "Aadhaar 9876543210 2", "Aadhaar 2026 0001234", "Aadhaar 25-12-26 104530"):
            assert safe_name(name, b"%PDF") == name
            assert scan_for_leaks(name) == []       # or saving the document would be refused

    def test_two_files_that_mask_alike_keep_separate_names(self):
        one, two = safe_name(f"scan_{NUMBER}", b"one"), safe_name(f"scan_{NUMBER}", b"two")
        assert one != two

    def test_the_guard_does_not_repeat_the_number_it_refuses(self):
        with pytest.raises(ValueError) as caught:
            assert_no_full_aadhaar({"span": f"{A} {B} {C}", NUMBER: 1})
        assert A not in str(caught.value) and "9010" in str(caught.value)

    def test_log_lines_and_tracebacks_are_masked(self):
        from clauseiq.logging_setup import MaskingFormatter

        try:
            raise RuntimeError(f"could not parse {A} {B} {C}")
        except RuntimeError as exc:
            record = logging.LogRecord("t", logging.ERROR, __file__, 1, "read %s",
                                       (NUMBER,), (type(exc), exc, exc.__traceback__))
        line = MaskingFormatter("%(message)s").format(record)
        assert "Traceback" in line and line.count("XXXX XXXX 9010") >= 2
        assert NUMBER not in line and f"{A} {B}" not in line


class TestQuestions:
    def test_a_number_in_a_question_reaches_nothing(self, isolated_data, monkeypatch):
        from clauseiq.audit import read_entries
        from clauseiq.rag import answer

        searched = []
        monkeypatch.setattr(answer, "retrieve", lambda q: searched.append(q) or [])
        result = answer.answer_question(f"Is {A} {B} {C} a valid number?")
        assert searched == [result.question] == ["Is XXXX XXXX 9010 a valid number?"]
        # The log used to refuse the whole entry, so the question went unrecorded.
        [entry] = read_entries()
        assert entry.payload["question"] == result.question


class TestIngestedText:
    """The same guarantees through the real ingestion path, on PDFs built in memory."""

    @staticmethod
    def _pdf(path: Path, lines: list[str], rotation: int = 0) -> Path:
        import pymupdf

        doc = pymupdf.open()
        page = doc.new_page()
        for i, line in enumerate(["Government of India", "Date of Birth 02/02/1983", *lines]):
            page.insert_text((72, 100 + 30 * i), line, fontsize=12)
        page.set_rotation(rotation)
        doc.save(str(path))
        doc.close()
        return path

    @pytest.mark.parametrize("rotation", [0, 90, 180, 270])
    def test_a_rotated_page_keeps_the_right_four_digits(self, tmp_path, rotation):
        from clauseiq.ingest import ingest_pdf

        path = self._pdf(tmp_path / "card.pdf", [f"{A} {B} {C}", "Address 12 Main Road"], rotation)
        doc = ingest_pdf(path, save_images=False)
        assert "XXXX XXXX 9010" in doc.full_text
        assert B not in doc.full_text
        assert doc.aadhaar_checksum_valid is True

    def test_a_number_in_the_file_name_goes_no_further(self, tmp_path):
        from clauseiq.extract import extract_document
        from clauseiq.extract.backends import get_backend

        path = self._pdf(tmp_path / f"scan{NUMBER}.pdf", ["Nothing else to see on this page"])
        doc = extract_document(path, backend=get_backend("heuristic"), save_images=False)
        assert doc.doc_id.startswith("scanXXXXXXXX9010_sha")
        assert NUMBER not in doc.model_dump_json()


class TestNoLeaksOnDisk:
    """The guarantee that matters: no full Aadhaar in anything ClauseIQ produces.

    ``data/raw/`` is excluded deliberately. Those PDFs are *inputs*, standing in for
    documents a bank receives, and a real Aadhaar document does contain the number. The
    rule applies to outputs: labels, artifacts, the database and the logs.
    """

    OUTPUT_DIRS = ("data/labels", "data/out", "data/cache")

    def test_ground_truth_labels_are_masked(self, repo_root: Path):
        for path in (repo_root / "data/labels").glob("*.json"):
            leaks = scan_for_leaks(json.loads(path.read_text()))
            assert not leaks, f"{path.name} leaks {leaks}"

    def test_output_artifacts_are_masked(self, repo_root: Path):
        checked = 0
        for directory in self.OUTPUT_DIRS:
            root = repo_root / directory
            if not root.exists():
                continue
            for path in root.rglob("*.json"):
                try:
                    payload = json.loads(path.read_text())
                except Exception:
                    continue
                checked += 1
                leaks = scan_for_leaks(payload)
                assert not leaks, f"{path} leaks {leaks[:3]}"
        assert checked >= 1, "no output artifacts were scanned"

    def test_source_tree_has_no_aadhaar_literals(self, repo_root: Path):
        # Test files legitimately contain synthetic numbers to test the masking itself.
        for path in (repo_root / "src").rglob("*.py"):
            leaks = scan_for_leaks(path.read_text())
            assert not leaks, f"{path} contains {leaks}"

    def test_database_has_no_unmasked_aadhaar(self, repo_root: Path):
        db = repo_root / "data/clauseiq.db"
        if not db.exists():
            pytest.skip("no database yet")
        conn = sqlite3.connect(str(db))
        try:
            tables = [
                r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            ]
            for table in tables:
                for row in conn.execute(f"SELECT * FROM {table}"):  # noqa: S608
                    for value in row:
                        if isinstance(value, str):
                            assert not find_aadhaar_like(value), \
                                f"{table} leaks an Aadhaar"
        finally:
            conn.close()


class TestScannerPrecision:
    """The scanner must not fire on things that merely contain twelve digits.

    A SHA-256 hash commonly contains a 12-digit run bounded by hex letters. An earlier
    version of the boundary check flagged every hash in the audit log, and a privacy
    guard that reports false leaks is one that gets disabled.
    """

    def test_sha256_hash_is_not_a_leak(self):
        digest = "9b528a54d713495810628e265bea0e38d19056f3c92d62103cc26cfd109347c0"
        assert find_aadhaar_like(digest) == []

    def test_entity_id_is_not_a_leak(self):
        assert find_aadhaar_like("name:d713495810628e26") == []

    def test_digits_embedded_in_an_identifier_are_not_a_leak(self):
        assert find_aadhaar_like("LN123456789010X") == []

    def test_a_real_aadhaar_is_still_caught(self):
        # The precision fix must not cost recall.
        assert find_aadhaar_like("Aadhaar 123456789010 on file") == ["123456789010"]
        assert find_aadhaar_like("Aadhaar: 1234 5678 9010") == ["1234 5678 9010"]
        assert find_aadhaar_like("(123456789010)") == ["123456789010"]


def test_a_row_of_decimals_after_a_label_is_not_a_number():
    """A row of the results table, which made `make privacy` fail on the project's own files."""
    from clauseiq.privacy import find_aadhaar, redact_aadhaar_in_text

    for row in (
        "| `kyc_aadhaar` | 100.0% | 100.0% | 100.0% | 40 | 0 |",
        "Aadhaar  100.0   100.0   100.0   40  0  0  0",          # as OCR reads it in the PDF
    ):
        assert not find_aadhaar(row) and not find_aadhaar(row, loose=True)
    # The checksum still outranks the look of it, and a stray dot does not hide a number.
    assert find_aadhaar("Aadhaar 104.7 382.5 619.3")
    assert find_aadhaar("Aadhaar 1047.3825.6193") and find_aadhaar("Aadhaar 1.0.4.7 3.8.2.5 6.1.9.3")
    assert "3825" not in redact_aadhaar_in_text("Aadhaar 99.5% 1047 3825 6193")
