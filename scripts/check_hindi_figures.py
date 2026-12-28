"""Check the figures in the Hindi text against the English versions of the same documents.

    python scripts/check_hindi_figures.py

Every cell of the PNB Housing charges tables, and every question of the RBI FAQ, is compared
with its English twin. Only rows both versions have are compared.

- matched: the figure is in the Hindi text and in the same cell or question in English
- missing: printed on the Hindi page, but ``[unreadable]`` or absent in the text
- wrong: in the Hindi text, but in neither the English nor the printed Hindi there, or out of
  its printed order

Where the two printed versions themselves differ, the difference is listed and not counted as an
error. Exit code 1 means a wrong figure.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import pymupdf

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.ingest.hindi_text import Piece, page_lines, stored_pieces  # noqa: E402

VALUE = re.compile(r"\d+(?:[.,]\d+)*%?")
# English page and table rows, Hindi page and table rows, what the row is about. Row numbers
# count the ruled rows on the page from 0, as PyMuPDF finds them.
CHARGES = [
    (4, [3], 3, [3], "processing fee"), (4, [4], 3, [4], "legal fee"),
    (4, [5], 3, [5], "prepayment, floating rate"), (4, [6], 3, [6], "prepayment, fixed rate"),
    (4, [7], 3, [7], "collection follow-up"), (4, [8], 3, [8], "overdue charges"),
    (4, [9], 3, [9], "legal recovery"), (4, [10], 3, [10], "statement of account"),
    (4, [11], 3, [11], "repayment schedule"), (4, [12], 3, [12], "list of documents"),
    (4, [13], 3, [13], "interest certificates"), (5, [2], 4, [2], "copy of documents"),
    (5, [3], 4, [3], "swap of repayment mode"), (5, [4], 4, [4], "rate change, fixed to floating"),
    (5, [5], 4, [5], "rate change, floating to floating"),
    (5, [6], 4, [6], "rate change, to fixed"),
    (5, [7], 4, [7, 8], "swap of property, original documents"),
    (5, [8], 4, [9], "CERSAI, after January 2016"), (5, [9], 4, [10], "CERSAI, before"),
    (5, [10], 4, [11], "CERSAI validation"), (5, [11], 4, [12], "MODT registration"),
    (5, [12], 4, [13], "ROC charge"), (5, [13], 4, [14], "documents not submitted"),
    (5, [14], 4, [15], "title search"), (5, [15], 4, [16], "franking"),
    (5, [16], 4, [17], "demand draft"), (5, [17, 18, 19, 20, 21], 4, [18], "notes 1 to 5"),
    (6, [2], 5, [2], "deposits, lock-in"), (6, [3], 5, [3], "deposits, 3 to 6 months"),
]


def values(pieces: list[Piece]) -> list[str]:
    """The figures in reading order, without currency signs, brackets or "st" endings."""
    return [v for p in pieces for v in VALUE.findall(p.text)]


class Document:
    """One PDF, read as the loader reads it."""

    def __init__(self, name: str, hindi: bool) -> None:
        cfg = load_config()
        self.pdf = pymupdf.open(cfg.path_for("public_docs_pdf") / f"{name}.pdf")
        self.hindi, self.ocr = hindi, cfg.path_for("public_docs_ocr") / name
        # A page is asked for once per table row, and reading one takes about a second.
        self.printed, self.text, self._ruled = map(cache, (self._printed, self._text, self._rows))

    def _printed(self, number: int) -> list[Piece]:
        """The figures and words stored in the PDF. Its digits are right in every file."""
        return stored_pieces(self.pdf[number - 1])

    def _text(self, number: int) -> list[list[Piece]]:
        """What the loader makes of the page, line by line."""
        if self.hindi:
            return page_lines(self.pdf[number - 1], number, self.ocr)
        return in_lines(self.printed(number))

    def _rows(self, number: int) -> list[Any]:
        return [r for t in self.pdf[number - 1].find_tables().tables for r in t.rows]

    def cells(self, number: int, rows: list[int]) -> list[tuple[float, ...]]:
        found = self._ruled(number)
        columns = max(len(found[i].cells) for i in rows)
        return [found[i].cells[c] for c in range(columns) for i in rows
                if c < len(found[i].cells) and found[i].cells[c]]


def in_lines(pieces: list[Piece], gap: float = 3.0) -> list[list[Piece]]:
    lines: list[list[Piece]] = []
    for piece in sorted(pieces, key=lambda p: (p.baseline, p.x0)):
        if lines and piece.baseline - lines[-1][0].baseline <= gap:
            lines[-1].append(piece)
        else:
            lines.append([piece])
    return [sorted(line, key=lambda p: p.x0) for line in lines]


def in_cells(lines: list[list[Piece]], cells: list[tuple[float, ...]]) -> list[str]:
    """Figures cell by cell, down each column, keeping the order the text has them in."""
    return [v for x0, y0, x1, y1 in cells for v in values(
        [p for line in lines for p in line
         if x0 <= (p.x0 + p.x1) / 2 < x1 and y0 <= (p.top + p.bottom) / 2 < y1])]


def compare(text: list[str], printed: list[str], english: list[str]) -> tuple[int, int, int, str]:
    """Counts of matched, missing and wrong, and a note when the printed versions differ."""
    have, page, twin = Counter(text), Counter(printed), Counter(english)
    missing = sum((page - have).values())
    wrong = sum((have - page).values())
    if not missing and not wrong and text != printed:
        wrong = sum(a != b for a, b in zip(text, printed))  # all there, but out of order
    notes = [f"only in the {name} version: {', '.join(only.elements())}"
             for name, only in (("Hindi", page - twin), ("English", twin - page)) if only]
    return sum((have & twin).values()), missing, wrong, "; ".join(notes)


def charges() -> list[tuple[str, tuple[int, int, int, str]]]:
    hi, en = (Document(f"pnb-housing-home-loan-mitc-{x}", x == "hi") for x in ("hi", "en"))
    out = []
    for en_page, en_rows, hi_page, hi_rows, label in CHARGES:
        ours, theirs = hi.cells(hi_page, hi_rows), en.cells(en_page, en_rows)
        out.append((label, compare(in_cells(hi.text(hi_page), ours),
                                   in_cells(in_lines(hi.printed(hi_page)), ours),
                                   in_cells(en.text(en_page), theirs))))
    return out


def by_question(pages: list[list[list[Piece]]]) -> dict[int, list[str]]:
    """Figures under each numbered question. A heading is the next number at the left margin."""
    found: dict[int, list[str]] = {0: []}
    current = 0
    for p in (p for page in pages for line in page for p in line):
        if p.text == f"{current + 1}." and p.x0 < 80:
            current += 1
            found[current] = []
        found[current] += values([p])
    return found


def main() -> int:
    totals = [0, 0, 0]
    results = {"PNB Housing charges tables": charges()}
    hi, en = Document("rbi-ombudsman-faq-2026-hi", True), Document("rbi-ombudsman-faq-2026-en", False)
    pages = lambda doc: range(1, doc.pdf.page_count + 1)  # noqa: E731
    text = by_question([hi.text(n) for n in pages(hi)])
    printed = by_question([in_lines(hi.printed(n)) for n in pages(hi)])
    english = by_question([en.text(n) for n in pages(en)])
    results["RBI ombudsman FAQ"] = [
        (f"question {q}" if q else "title", compare(text.get(q, []), printed[q], english.get(q, [])))
        for q in printed]
    for name, rows in results.items():
        sums = [sum(r[k] for _, r in rows) for k in range(3)]
        totals = [a + b for a, b in zip(totals, sums)]
        print(f"{name}: {len(rows)} rows, matched {sums[0]}, missing {sums[1]}, wrong {sums[2]}")
        for label, (matched, missing, wrong, note) in rows:
            if missing or wrong or note:
                print(f"  {label}: matched {matched}, missing {missing}, wrong {wrong}"
                      + (f"; {note}" if note else ""))
    print(f"all: matched {totals[0]}, missing {totals[1]}, wrong {totals[2]}")
    return 1 if totals[2] else 0


if __name__ == "__main__":
    raise SystemExit(main())
