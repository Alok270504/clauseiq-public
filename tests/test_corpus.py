"""Corpus integrity.

The evaluation rests on this corpus, so the properties it is supposed to have are
asserted rather than assumed. A silently broken corpus produces confident wrong numbers.
"""

from __future__ import annotations

import json

import pytest

from clauseiq.schemas import DOC_TYPES, spec

pytestmark = pytest.mark.skipif(
    not (__import__("pathlib").Path("data/labels/_manifest.json")).exists(),
    reason="corpus not generated; run `make data`",
)


needs_pdfs = pytest.mark.skipif(
    not (__import__("pathlib").Path(__file__).resolve().parents[1] / "data/raw").exists(),
    reason="the made-up PDFs are not in this repository; run `make data`",
)


@pytest.fixture(scope="module")
def manifest(repo_root):
    return json.loads((repo_root / "data/labels/_manifest.json").read_text())


class TestManifest:
    def test_document_count_matches_config(self, manifest):
        from clauseiq.config import load_config

        cfg = load_config()
        expected = (int(cfg.get("corpus.kyc_count")) + int(cfg.get("corpus.loan_count"))
                    + int(cfg.get("corpus.claim_count")))
        assert manifest["total_documents"] == expected

    def test_every_document_type_is_represented(self, manifest):
        assert set(manifest["by_doc_type"]) == set(DOC_TYPES)

    def test_scanned_and_defective_documents_exist(self, manifest):
        assert manifest["scanned_documents"] > 0
        assert manifest["defective_documents"] > 0

    def test_defects_are_spread_across_types(self, manifest):
        """A per-defect detection rate computed on one document would be noise."""
        tally = manifest["defects_by_type"]
        assert len(tally) >= 6, f"only {len(tally)} defect types present"
        assert min(tally.values()) >= 2, f"a defect type has too few examples: {tally}"


class TestLabels:
    @needs_pdfs
    def test_every_label_has_a_pdf(self, repo_root, labels):
        for doc_id in labels:
            assert (repo_root / f"data/raw/{doc_id}.pdf").exists(), doc_id

    def test_label_fields_match_the_schema(self, labels):
        for doc_id, label in labels.items():
            expected = set(spec(label["doc_type"]).field_names)
            actual = set(label["fields"])
            assert actual == expected, f"{doc_id}: {actual ^ expected}"

    def test_labels_carry_a_reference_name(self, labels):
        # Needed for the cross-document name validator.
        for doc_id, label in labels.items():
            assert label.get("reference_name"), doc_id

    def test_required_fields_are_populated_unless_defective(self, labels):
        """A missing required field must be explained by an injected defect."""
        for doc_id, label in labels.items():
            missing = [
                name for name in spec(label["doc_type"]).required_names
                if not label["fields"].get(name)
            ]
            if missing:
                assert label["defects"], \
                    f"{doc_id} is missing {missing} with no defect recorded"

    def test_aadhaar_labels_store_only_the_last_four_digits(self, labels):
        for doc_id, label in labels.items():
            value = label["fields"].get("aadhaar_number")
            if value:
                assert value.startswith("XXXX XXXX"), f"{doc_id} stores {value!r}"


@needs_pdfs
class TestScannedDocuments:
    def test_scanned_pdfs_have_no_text_layer(self, repo_root, labels):
        """If a "scan" kept its text layer the OCR path would never be exercised.

        This is the assertion that keeps the OCR metrics meaningful: without it a
        regression in the generator would silently turn every scan back into a text-layer
        document and the OCR numbers would quietly become text-layer numbers.
        """
        import pymupdf

        checked = 0
        for doc_id, label in labels.items():
            if not label.get("is_scanned"):
                continue
            doc = pymupdf.open(repo_root / f"data/raw/{doc_id}.pdf")
            try:
                text = "".join((page.get_text() or "") for page in doc)
            finally:
                doc.close()
            assert len(text.strip()) < 50, f"{doc_id} still has a text layer"
            checked += 1
        assert checked > 0, "no scanned documents were checked"

    def test_text_layer_pdfs_do_have_text(self, repo_root, labels):
        import pymupdf

        for doc_id, label in labels.items():
            if label.get("is_scanned"):
                continue
            doc = pymupdf.open(repo_root / f"data/raw/{doc_id}.pdf")
            try:
                text = "".join((page.get_text() or "") for page in doc)
            finally:
                doc.close()
            assert len(text.strip()) >= 50, f"{doc_id} has no text layer"


class TestQuestionSet:
    def test_gold_documents_exist_in_the_corpus(self, repo_root):
        qa = json.loads((repo_root / "data/qa_set.json").read_text())
        available = {p.stem for p in (repo_root / "data/reference").glob("*.md")}
        for q in qa["questions"]:
            for gold in q.get("gold_docs", []):
                assert gold in available, f"{q['id']} cites missing doc {gold}"

    def test_question_ids_are_unique(self, repo_root):
        qa = json.loads((repo_root / "data/qa_set.json").read_text())
        ids = [q["id"] for q in qa["questions"]]
        assert len(ids) == len(set(ids))

    def test_unanswerable_questions_have_no_gold_documents(self, repo_root):
        qa = json.loads((repo_root / "data/qa_set.json").read_text())
        for q in qa["questions"]:
            if not q["answerable"]:
                assert not q.get("gold_docs")

    def test_refusal_cases_are_present(self, repo_root):
        """Without unanswerable questions, refusal accuracy cannot be measured."""
        qa = json.loads((repo_root / "data/qa_set.json").read_text())
        assert sum(1 for q in qa["questions"] if not q["answerable"]) >= 4


class TestReproducibility:
    """The corpus must not drift with the calendar.

    Every relative date in these documents (a bill 40 days old, a passport expiring in
    six years, a date of birth) was originally derived from the wall clock, so
    regenerating the corpus on a different day produced different documents from the same
    seed. That silently breaks the claim that the published numbers are reproducible,
    which is the claim this project most needs to be true. Both the generator's own date
    arithmetic and Faker's date_of_birth are now pinned to `corpus.as_of_date`.
    """

    def test_people_are_deterministic_for_a_fixed_reference_date(self):
        import sys
        from datetime import date
        from pathlib import Path as _P

        sys.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts"))
        from _corpus_people import build_people

        as_of = date(2026, 10, 5)
        a = build_people(10, seed=42, as_of=as_of)
        b = build_people(10, seed=42, as_of=as_of)
        assert [p.__dict__ for p in a] == [p.__dict__ for p in b]

    def test_dates_of_birth_follow_the_reference_date(self):
        """The regression: an unpinned DOB shifted by one day per day elapsed."""
        import sys
        from datetime import date
        from pathlib import Path as _P

        sys.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts"))
        from _corpus_people import build_people

        a = build_people(5, seed=42, as_of=date(2026, 10, 5))
        b = build_people(5, seed=42, as_of=date(2026, 10, 11))
        assert [p.dob for p in a] != [p.dob for p in b], \
            "dates of birth ignored the reference date, so the corpus would drift"

    def test_manifest_records_the_reference_date(self, manifest):
        # Without this recorded, a future reader cannot tell which corpus a result came
        # from.
        assert manifest.get("as_of_date"), "manifest does not record as_of_date"

    def test_generator_uses_no_wall_clock_dates(self):
        """A direct `date.today()` in the builders would reintroduce the drift."""
        from pathlib import Path as _P

        root = _P(__file__).resolve().parents[1]
        for name in ("scripts/_corpus_docs.py", "scripts/_corpus_people.py"):
            text = (root / name).read_text()
            # The helper and the default parameter are the only permitted mentions.
            offending = [
                line.strip() for line in text.splitlines()
                if "date.today()" in line
                and "or date.today()" not in line
                and not line.strip().startswith("#")
            ]
            assert not offending, f"{name} uses the wall clock: {offending}"
