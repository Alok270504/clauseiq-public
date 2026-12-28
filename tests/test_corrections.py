"""The rules that change a model's answer. What they leave alone matters as much as what they
change: a rule that blanked a real name would be worse than the errors it was written for."""

from __future__ import annotations

import pytest

from clauseiq.audit.log import read_entries
from clauseiq.extract import extract_document
from clauseiq.extract.backends.base import LLMResponse
from clauseiq.extract.corrections import RULES, correct
from clauseiq.review import enqueue, override_field

BY_LINE = "Passport No. : P1234567\nSurname : {}\nGiven Name(s) : {}\nNationality : INDIAN"
ONE_LINE = "Type > P Surname : {} Given Name(s) : {} Nationality : INDIAN Sex ed"


class TestEmptyWording:
    @pytest.mark.parametrize("printed", [
        "Not declared", "NOT APPLICABLE", "(not available)", "Not provided", "N/A", "n.a.", "NA",
        "None", "Nil", "- NIL -", "-", "--", "\u2014", "....", "null",
    ])
    @pytest.mark.parametrize("kind", ["name", "text", "address", "ifsc", "date"])
    def test_wording_for_nothing_is_stored_as_blank(self, kind, printed):
        assert correct(kind, printed, "") == (None, "empty_wording")

    @pytest.mark.parametrize("value", [
        "Nil Ratan Sircar", "Nilesh Nanda", "Na Li", "Nona Naidu", "Noni Null", "Notan Das",
        "No 12, MG Road", "Not Only Cars Garage Pvt", "Nanda Nursing Home", "A", "0",
    ])
    def test_a_value_that_only_contains_such_wording_is_kept(self, value):
        assert correct("name", value, "") == (value, None)
        assert correct("address", value, "") == (value, None)

    @pytest.mark.parametrize("kind", ["amount", "rate", "int"])
    def test_nil_in_an_amount_may_mean_zero_so_a_person_decides(self, kind):
        for printed in ("Nil", "None", "-"):
            assert correct(kind, printed, "") == (printed, None)
        assert correct(kind, "Not applicable", "") == (None, "empty_wording")

    def test_nothing_to_correct(self):
        assert correct("name", None, "") == (None, None)


class TestNameOrder:
    @pytest.mark.parametrize("page", [BY_LINE, ONE_LINE], ids=["by_line", "one_line"])
    @pytest.mark.parametrize("surname, given", [
        ("GALA", "AYUSHMAN"),
        ("DAS GUPTA", "ANITA"),
        ("NAIR", "MEERA LAKSHMI"),
        ("D'SOUZA", "MARIA"),
        ("IYER", "K. R."),
        ("KUMAR", "RAJ KUMAR"),          # one word in both parts
    ])
    def test_given_names_go_first(self, page, surname, given):
        text = page.format(surname, given)
        assert correct("name", f"{surname} {given}", text) == (f"{given} {surname}", "name_order")
        assert correct("name", f"{surname}, {given}", text) == (f"{given} {surname}", "name_order")
        # Already right, so it is not marked as changed.
        assert correct("name", f"{given} {surname}", text) == (f"{given} {surname}", None)

    @pytest.mark.parametrize("page", [
        "Surname\nGALA\nGiven Name(s)\nAYUSHMAN\nNationality",       # value under its label
        "Surname/Given Name(s) Surname GALA Given Names AYUSHMAN",
        "First Name: Ayushman   Last Name: Gala",
        "Forename AYUSHMAN Family Name GALA",
        "Surname : GALA Given Name(5) : AYUSHMAN Nationality",        # as OCR misreads "(s)"
    ])
    def test_other_ways_of_printing_the_parts(self, page):
        assert correct("name", "Gala Ayushman", page) == ("Ayushman Gala", "name_order")

    def test_a_middle_name_goes_in_the_middle(self):
        page = "Last Name : Sharma\nFirst Name : Ravi\nMiddle Name : Kant\nDate of Birth"
        assert correct("name", "Sharma Ravi Kant", page) == ("Ravi Kant Sharma", "name_order")

    @pytest.mark.parametrize("value, page", [
        ("GALA AYUSHMAN", "Name : GALA AYUSHMAN"),                    # not printed in parts
        ("GALA AYUSHMAN", "Name (surname first) : GALA AYUSHMAN"),
        ("MEERA LAKSHMI", BY_LINE.format("", "MEERA LAKSHMI")),        # no surname
        ("GALA AYUSHMAN", BY_LINE.format("GAL4", "AYUSHMAN")),         # OCR misread one part
        ("GALA RAVI", BY_LINE.format("GALA", "AYUSHMAN")),             # somebody else
        ("GALA", BY_LINE.format("GALA", "AYUSHMAN")),
        ("GALA AYUSHMAN RAVI", BY_LINE.format("GALA", "AYUSHMAN")),    # a word not on the page
        ("GALA AYUSHMAN", "Surname Given Name(s) Nationality\nGALA AYUSHMAN INDIAN"),
    ])
    def test_anything_uncertain_is_left_alone(self, value, page):
        assert correct("name", value, page) == (value, None)

    def test_only_names_are_reordered(self):
        assert correct("text", "GALA AYUSHMAN", BY_LINE.format("GALA", "AYUSHMAN"))[1] is None


# ---------------------------------------------------------------------------
# Through the pipeline
# ---------------------------------------------------------------------------

class Copies:
    """A backend that copies what is printed, as the model did."""

    name, model = "copies", "test"

    def __init__(self, **answers: str | None) -> None:
        self.answers = answers

    def generate_json(self, prompt, schema, *, system=None, cache_key_extra=""):
        return LLMResponse(model=self.model, backend=self.name, parsed={
            name: {"value": self.answers.get(name), "source_page": 1,
                   "source_span": f"{self.answers.get(name)}", "confidence": 1.0}
            for name in schema["properties"]
        })


def extracted(tmp_path, isolated_data, lines, doc_type, **answers):
    pymupdf = pytest.importorskip("pymupdf")
    pdf = pymupdf.open()
    page = pdf.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 72 + 20 * i), line)
    path = tmp_path / "doc.pdf"
    pdf.save(str(path))
    return extract_document(
        path, backend=Copies(**answers), doc_type=doc_type, save_images=False)


PASSPORT = ("REPUBLIC OF INDIA", "Passport No. : P1234567", "Surname : GALA",
            "Given Name(s) : AYUSHMAN", "Date of Birth : 14/12/1975", "Place of Issue : N/A",
            "Date of Expiry : 22/07/2032")
READ = {"passport_number": "P1234567", "date_of_birth": "14/12/1975",
        "date_of_expiry": "22/07/2032"}


class TestThroughThePipeline:
    def test_the_model_answer_and_the_rule_are_kept(self, tmp_path, isolated_data):
        doc = extracted(tmp_path, isolated_data, PASSPORT, "kyc_passport",
                        full_name="GALA AYUSHMAN", place_of_issue="N/A", **READ)
        name, place = doc.field("full_name"), doc.field("place_of_issue")
        assert (name.value, name.model_value, name.changed_by_rule) == (
            "AYUSHMAN GALA", "GALA AYUSHMAN", "name_order")
        assert (place.value, place.model_value, place.changed_by_rule) == (
            None, "N/A", "empty_wording")
        number = doc.field("passport_number")
        assert (number.value, number.model_value, number.changed_by_rule) == (
            "P1234567", None, None)
        assert not doc.requires_review

    def test_filler_in_a_required_field_sends_the_document_to_a_person(
        self, tmp_path, isolated_data
    ):
        """With no reference name to compare with, it used to pass as a name."""
        doc = extracted(tmp_path, isolated_data, PASSPORT, "kyc_passport",
                        full_name="Not available", **READ)
        assert doc.field("full_name").value is None
        assert doc.field("full_name").entity_id is None
        assert doc.review_reasons == ["full_name: required field is missing"]

    def test_a_reviewer_can_see_it_afterwards(self, tmp_path, isolated_data, temp_db):
        doc = extracted(tmp_path, isolated_data, PASSPORT, "kyc_passport",
                        full_name="GALA AYUSHMAN", **READ)
        enqueue(doc, conn=temp_db)
        [entry] = read_entries(doc_id=doc.doc_id, conn=temp_db)
        assert entry.payload["changed_by_rule"] == {"full_name": "name_order"}

        item = override_field(doc.doc_id, "full_name", "Ayushman R Gala", actor="asha",
                              reason="initial missing", conn=temp_db)
        field = next(f for f in item.artifact["fields"] if f["name"] == "full_name")
        assert field["original_value"] == field["model_value"] == "GALA AYUSHMAN"
        entry = next(e for e in read_entries(conn=temp_db) if e.action == "override")
        assert entry.old_value == "AYUSHMAN GALA"
        assert entry.payload["model_value"] == "GALA AYUSHMAN"
        assert entry.payload["changed_by_rule"] == "name_order"

    def test_the_console_explains_every_rule(self, repo_root, monkeypatch):
        pytest.importorskip("streamlit")
        monkeypatch.syspath_prepend(str(repo_root / "app"))
        from _shared import rule_note

        assert rule_note({"value": "x"}) is None                # artifacts from before this
        for rule, meaning in RULES.items():
            note = rule_note({"changed_by_rule": rule, "model_value": "Not declared"})
            assert meaning in note and "Not declared" in note
