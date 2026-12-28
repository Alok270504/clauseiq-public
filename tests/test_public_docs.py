"""Reading real PDFs: page numbers, splitting, and never a guessed figure.

Everything here is made up. No real document is needed or read.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pymupdf
import pytest

from clauseiq.config import load_config
from clauseiq.ingest.hindi_text import UNREADABLE, Piece, line_text, merge, stored_pieces
from clauseiq.rag.public_docs import (
    OCR_READING, PublicDoc, chunk_public_doc, load_public_docs, read_pages, split_page,
)

LOREM = "The borrower may ask the branch for a printed copy of any paper held with the loan file."


@pytest.fixture
def made_up(tmp_path: Path) -> PublicDoc:
    """Six pages: text, a fee table, a blank page, a long page, a footnoted figure, an end page."""
    pdf = pymupdf.open()
    for n in range(1, 7):
        page = pdf.new_page()
        page.insert_text((50, 40), "Example Lender Ltd. Sample Loan Terms", fontsize=9)
        page.insert_text((50, 810), f"Page {n} of 6", fontsize=9)
        if n == 1:
            page.insert_text((50, 100), "These sample terms are for a loan that does not exist.")
        if n == 2:
            for row, (name, fee) in enumerate([("Processing fee", "1.25% + GST"),
                                               ("Late payment", "18% a year"),
                                               ("Closing early", "Rs 4,321/-")]):
                page.insert_text((50, 100 + 20 * row), name)
                page.insert_text((300, 100 + 20 * row), fee)
        if n == 4:
            for row in range(30):
                page.insert_text((50, 80 + 20 * row), f"{row + 1}. {LOREM}", fontsize=9)
        if n == 5:
            page.insert_text((50, 100), "Total to be repaid 23,274", fontsize=11)
            page.insert_text((180.5, 95), "9", fontsize=6)
        if n == 6:
            page.insert_text((50, 100), "Papers are returned within 30 days of closing the loan.")
    path = tmp_path / "example-lender-terms.pdf"
    pdf.save(path)
    return PublicDoc("example-lender-terms", "Example Lender: Sample Loan Terms", "Example Lender",
                     path, "", 1, 6, False, "", "1")


class TestReadingPages:
    def test_headers_footers_and_blank_pages_leave_nothing(self, made_up):
        pages = read_pages(made_up)
        assert pages[3] == []
        assert not any("Example Lender Ltd" in line or line.startswith("Page ")
                       for lines in pages.values() for line in lines)

    def test_a_fee_stays_on_the_line_of_its_row(self, made_up):
        assert read_pages(made_up)[2] == [
            "Processing fee 1.25% + GST", "Late payment 18% a year", "Closing early Rs 4,321/-"]

    def test_a_footnote_mark_never_joins_a_figure(self, made_up):
        assert read_pages(made_up)[5] == ["Total to be repaid 23,274"]

    def test_only_the_wanted_pages_are_read(self, made_up):
        made_up.first_page, made_up.last_page = 5, 6
        assert sorted(read_pages(made_up)) == [5, 6]


class TestSplitting:
    def test_page_numbers_are_the_pdfs_own(self, made_up):
        chunks = chunk_public_doc(made_up, read_pages(made_up))
        assert next(c for c in chunks if "1.25%" in c.text).page == 2
        assert next(c for c in chunks if "30 days" in c.text).page == 6
        assert {c.page for c in chunks} == {1, 2, 4, 5, 6}

    def test_limits_names_and_ids(self, made_up):
        chunks = chunk_public_doc(made_up, read_pages(made_up))
        limit = int(load_config().get("rag.chunk_chars"))
        assert all(len(c.text) <= limit and c.text.startswith(made_up.title) for c in chunks)
        assert [c.index for c in chunks] == list(range(1, len(chunks) + 1))
        assert len({c.chunk_id for c in chunks}) == len(chunks)

    def test_no_line_is_lost_or_cut(self):
        lines = [f"{n} {LOREM}"[: 40 + n] for n in range(60)]
        parts = split_page(lines, 300, 80)
        assert all(len(p) <= 300 for p in parts)
        assert list(dict.fromkeys(line for p in parts for line in p.split("\n"))) == lines

    def test_neighbouring_parts_share_a_line(self):
        parts = split_page([f"line {n} of the page" for n in range(40)], 200, 60)
        assert all(set(a.split("\n")) & set(b.split("\n")) for a, b in zip(parts, parts[1:]))


class TestSourceList:
    def entry(self, path: Path, **changes) -> dict:
        return {"file": path.name, "publisher": "Example Lender", "title": "Terms", "pages": 6,
                "version": "Version 3", "date": "2026-01-01", "date_is": "server date",
                "status": "in use", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                **changes}

    def write(self, folder: Path, *entries: dict) -> Path:
        path = folder / "sources.json"
        path.write_text(json.dumps({"documents": list(entries)}))
        return path

    def test_an_upload_date_is_not_passed_on_as_an_effective_date(self, made_up):
        folder = made_up.path.parent
        sources = self.write(folder, self.entry(made_up.path))
        doc = load_public_docs(sources, folder)[0]
        assert (doc.effective_date, doc.version, doc.hindi) == ("", "3", False)
        printed = self.entry(made_up.path, date_is="effective date printed in the document",
                             reading=OCR_READING, pages_used=[2, 4])
        doc = load_public_docs(self.write(folder, printed), folder)[0]
        assert (doc.effective_date, doc.hindi, doc.first_page, doc.last_page) == (
            "2026-01-01", True, 2, 4)

    def test_a_different_file_is_refused(self, made_up):
        folder = made_up.path.parent
        sources = self.write(folder, self.entry(made_up.path, sha256="0" * 64))
        with pytest.raises(RuntimeError, match="not the file recorded"):
            load_public_docs(sources, folder)

    def test_documents_not_in_use_are_left_out(self, made_up):
        folder = made_up.path.parent
        sources = self.write(folder, self.entry(made_up.path, status="left out"))
        assert load_public_docs(sources, folder) == []


def at(text: str, kind: str, x0: float, x1: float, y: float = 100, **more) -> Piece:
    return Piece(text, kind, x0, x1, y - 10, y + 2, y, **more)


def text(stored: list[Piece], ocr: list[Piece], **more) -> list[str]:
    return [line_text(line) for line in merge(stored, ocr, **more)]


class TestHindiMerge:
    """Words come from OCR and figures from the PDF. The stored Hindi letters are never shown."""

    FEE = [at("शुल्xक", "hindi", 50, 90), at("1%", "figure", 100, 115),
           at("ऋxण", "hindi", 125, 150)]

    def test_a_figure_ocr_lost_is_put_back_in_its_place(self):
        ocr = [at("शुल्क", "ocr", 51, 89), at("%", "ocr", 108, 115), at("ऋण", "ocr", 126, 149)]
        assert text(self.FEE, ocr) == ["शुल्क 1% ऋण"]

    def test_the_full_stop_ocr_reads_for_a_1_is_not_kept(self):
        ocr = [at("शुल्क", "ocr", 51, 89), at("।", "ocr", 100, 104), at("ऋण", "ocr", 126, 149)]
        assert text(self.FEE, ocr) == ["शुल्क 1% ऋण"]

    def test_a_figure_only_ocr_reports_is_not_trusted(self):
        ocr = [at("शुल्क", "ocr", 51, 89), at("750", "ocr", 300, 330), at("ऋण", "ocr", 126, 149)]
        assert text(self.FEE, ocr) == [f"शुल्क 1% ऋण {UNREADABLE}"]

    def test_a_stored_figure_nobody_can_see_is_not_trusted(self):
        ocr = [at("शुल्क", "ocr", 51, 89), at("ऋण", "ocr", 126, 149)]
        assert text(self.FEE, ocr, visible=lambda p: False) == [f"शुल्क {UNREADABLE} ऋण"]

    def test_two_figures_in_one_place_are_not_trusted(self):
        stored = [at("1%", "figure", 100, 115), at("2%", "figure", 101, 116)]
        assert text(stored, []) == [UNREADABLE]

    def test_a_figure_in_the_middle_of_one_ocr_word_is_not_trusted(self):
        ocr = [at("शुल्कऋण", "ocr", 50, 150)]
        assert "1%" not in text(self.FEE, ocr)[0] and UNREADABLE in text(self.FEE, ocr)[0]

    def test_a_word_ocr_missed_is_marked_not_dropped(self):
        """ "न" (not) can be stored as a lone vowel sign. Losing it reverses the sentence."""
        stored = [at("भुगतान", "hindi", 50, 90), at("\u093f", "hindi", 95, 100),
                  at("करें", "hindi", 105, 130)]
        ocr = [at("भुगतान", "ocr", 50, 90), at("करें", "ocr", 105, 130)]
        assert text(stored, ocr) == [f"भुगतान {UNREADABLE} करें"]

    def test_a_tall_box_stays_on_its_own_line(self):
        stored = [at("एक", "hindi", 50, 70, 100), at("दो", "hindi", 50, 70, 114),
                  at("5", "figure", 80, 86, 114)]
        ocr = [Piece("एक", "ocr", 50, 70, 90, 116, 116, confidence=90),
               at("दो", "ocr", 50, 70, 114)]
        assert text(stored, ocr) == ["एक", "दो 5"]

    def test_lettering_inside_a_picture_is_ignored(self):
        assert text([at("5", "figure", 80, 86)], [at("1988", "ocr", 300, 320)],
                    pictures=[(290, 80, 330, 110)]) == ["5"]

    def test_stored_pieces_split_at_the_script_and_skip_raised_marks(self):
        page = pymupdf.open().new_page()
        page.insert_text((50, 100), "Rs 750/- + GST", fontsize=11)
        assert [(p.text, p.kind) for p in stored_pieces(page)] == [
            ("Rs", "latin"), ("750/-", "figure"), ("+", "mark"), ("GST", "latin")]
