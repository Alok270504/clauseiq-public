"""Hindi PDF text: the words from OCR, the figures and English from the PDF itself.

Every Hindi PDF in the public-document test showed the right page and stored the wrong
letters behind it. OCR reads the letters well and loses figures: it returned a printed "1%"
as "%" and "10,000" as "0,000". The stored digits and English are correct, and so is the
stored position of every word, including the garbled ones. So each source supplies the part
it gets right, and the stored positions say where everything goes.

**No figure is ever guessed.** One goes into the text only when its place on the printed line
is clear. Otherwise it becomes ``[unreadable]``, because a wrong fee is worse than a missing one.
That covers a stored figure nobody can see on the page, two figures in one place, a figure in
the middle of what OCR read as a single word, and a figure only OCR reports.
"""

from __future__ import annotations

import csv
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from clauseiq.config import load_config

UNREADABLE = "[unreadable]"

_HINDI = re.compile(r"[\u0900-\u0963\u0970-\u097f]")
# Printed as they are stored. Everything else outside ASCII is a garbled Hindi letter, even when
# it looks like a rare Latin one: "क्या" is stored as "Ɛा".
_PLAIN = re.compile(r"[\x21-\x7e\u20b9\u2010-\u2027\u00b0\uf0b7\u0964\u0965]")
# Marks that sit on a letter. One of these alone is a fragment of the word beside it. A lone
# vowel sign is not: the whole word "न" (not) is stored as one, so it must never be dropped.
_FRAGMENT = re.compile(r"[\u0900-\u0903\u093c\u094d\u200c\u200d]+")
_FIGURE_OR_LATIN = re.compile(r"[0-9A-Za-z]")
_ANY_DIGIT = re.compile(r"\d")
# Table borders come back from OCR as bars and rows of dots.
_BORDER = re.compile(r"[|¦]+|[._…]{3,}")
_SUPERSCRIPT = 1  # PyMuPDF's span flag


@dataclass
class Piece:
    """Something printed on a line. ``kind`` is figure, latin, mark, hindi or unreadable."""

    text: str
    kind: str
    x0: float
    x1: float
    top: float
    bottom: float
    baseline: float
    confidence: float = 0.0
    joined: bool = False  # printed with no space between it and Hindi letters

    def shared_width(self, other: "Piece") -> float:
        """Width the two have in common, or 0 when they are on different lines."""
        shared = min(self.bottom, other.bottom) - max(self.top, other.top)
        if shared < 0.5 * min(self.bottom - self.top, other.bottom - other.top):
            return 0.0
        return max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))

    @property
    def width(self) -> float:
        return max(self.x1 - self.x0, 0.01)


def stored_pieces(page: Any) -> list[Piece]:
    """The PDF's own text, cut where Hindi letters meet anything else.

    The letters of a ``hindi`` piece are wrong and only its position is used. Footnote marks
    are left out, since a small raised 3 would otherwise read as a figure.
    """
    pieces: list[Piece] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            run: list[tuple[str, tuple[float, ...], float]] = []
            word: list[Piece] = []
            hindi = False
            for span in line["spans"]:
                if span["flags"] & _SUPERSCRIPT:
                    continue
                for char in span["chars"]:
                    c = char["c"]
                    is_hindi = not _PLAIN.match(c)
                    if c.isspace() or (run and is_hindi != hindi):
                        _finish(run, hindi, word)
                        run = []
                    if c.isspace():
                        word = _end_word(word, pieces)
                    else:
                        hindi = is_hindi
                        run.append((c, char["bbox"], char["origin"][1]))
            _finish(run, hindi, word)
            _end_word(word, pieces)
    return pieces


def _end_word(word: list[Piece], out: list[Piece]) -> list[Piece]:
    mixed = any(p.kind == "hindi" for p in word)
    for piece in word:
        piece.joined = mixed
        if piece.kind != "hindi" or not _FRAGMENT.fullmatch(piece.text):
            out.append(piece)
    return []


def _finish(run: list[tuple[str, tuple[float, ...], float]], hindi: bool, out: list[Piece]) -> None:
    if not run:
        return
    text = "".join(c for c, _, _ in run)
    if hindi:
        kind = "hindi"
    elif _ANY_DIGIT.search(text):
        kind = "figure"
    else:
        kind = "latin" if _FIGURE_OR_LATIN.search(text) else "mark"
    boxes = [b for _, b, _ in run]
    out.append(Piece(text, kind, min(b[0] for b in boxes), max(b[2] for b in boxes),
                     min(b[1] for b in boxes), max(b[3] for b in boxes), run[0][2]))


def merge(
    stored: list[Piece], ocr: list[Piece], *, pictures: list[tuple[float, ...]] = (),
    visible: Any = None, min_overlap: float = 0.25, line_gap: float = 3.0,
) -> list[list[Piece]]:
    """Return the page as printed lines, each a list of pieces from left to right.

    ``visible`` says whether a piece can be seen on the rendered page. ``min_overlap`` is the
    share of the narrower box that two pieces must have in common to count as the same print.
    """
    words = [p for p in stored if p.kind == "hindi"]
    # OCR returns the punctuation that touches a Hindi word along with the word.
    fixed = [Piece(**vars(p)) for p in stored
             if p.kind != "hindi" and not (p.kind == "mark" and p.joined)]
    same = lambda a, b: a.shared_width(b) >= min_overlap * min(a.width, b.width)  # noqa: E731

    figures = [p for p in fixed if p.kind in ("figure", "latin")]
    # Found first and marked afterwards, so that both of two overlapping figures are marked.
    doubtful = [p for p in figures if any(same(p, o) for o in figures if o is not p)
                or (visible is not None and not visible(p))]
    for piece in doubtful:
        piece.text, piece.kind = UNREADABLE, "unreadable"

    placed: list[Piece] = []
    covered: list[Piece] = []
    for read in sorted(ocr, key=lambda p: -p.confidence):
        text = _BORDER.sub("", read.text).strip()
        middle = ((read.x0 + read.x1) / 2, (read.top + read.bottom) / 2)
        if not text or any(x0 <= middle[0] <= x1 and y0 <= middle[1] <= y1
                           for x0, y0, x1, y1 in pictures):
            continue  # a border, or lettering inside a logo
        under = [w for w in words if same(read, w)]
        beside = [f for f in fixed if f.kind != "mark" and same(read, f)]
        if under:
            # A tall box can touch two printed lines. It belongs to the one where a word of the
            # same width stands in the same place.
            best = max(under, key=lambda w: read.shared_width(w)
                       / (max(read.x1, w.x1) - min(read.x0, w.x0))
                       * (min(read.bottom, w.bottom) - max(read.top, w.top)))
            under = [w for w in under if abs(w.baseline - best.baseline) <= line_gap]
            beside = [f for f in beside if abs(f.baseline - best.baseline) <= line_gap]
        if not under:
            if not any(same(read, f) for f in fixed) and _ANY_DIGIT.search(text):
                # A figure nobody else can vouch for.
                near = min(stored, key=lambda p: abs(p.bottom - read.bottom), default=read)
                placed.append(Piece(UNREADABLE, "unreadable", read.x0, read.x1, read.top,
                                    read.bottom, near.baseline))
            continue  # OCR's own version of something the PDF stores correctly
        for f in beside:
            if any(w.x1 <= f.x0 + 1 for w in under) and any(w.x0 >= f.x1 - 1 for w in under):
                f.text, f.kind = UNREADABLE, "unreadable"
        if beside:
            text = "".join(c for c in text if not _ANY_DIGIT.match(c) and not ("A" <= c <= "z"))
        elif _FIGURE_OR_LATIN.search(text) or _ANY_DIGIT.search(text):
            text = UNREADABLE  # part of a Hindi word was taken for a digit or an English letter
        # From here on the word has its printed line's height, not the height OCR gave it.
        first = min(under, key=lambda w: w.x0)
        read = Piece(text, "ocr", read.x0, read.x1, first.top, first.bottom, first.baseline)
        if sum(read.shared_width(c) for c in covered) > 0.5 * read.width:
            continue  # OCR returned the same word twice
        covered.append(read)
        if not _HINDI.search(text) and text != UNREADABLE:
            continue
        placed.append(Piece(text, "unreadable" if text == UNREADABLE else "hindi",
                            first.x0, read.x1, first.top, first.bottom, first.baseline))

    for w in words:
        if sum(w.shared_width(c) for c in covered) < min_overlap * w.width:
            placed.append(Piece(UNREADABLE, "unreadable", w.x0, w.x1, w.top, w.bottom, w.baseline))

    lines: list[list[Piece]] = []
    for piece in sorted(fixed + placed, key=lambda p: (p.baseline, p.x0)):
        if lines and piece.baseline - lines[-1][0].baseline <= line_gap:
            lines[-1].append(piece)
        else:
            lines.append([piece])
    return [sorted(line, key=lambda p: p.x0) for line in lines]


def line_text(line: list[Piece]) -> str:
    """One printed line as text, with runs of ``[unreadable]`` reduced to one."""
    out: list[str] = []
    for piece in line:
        if piece.text != UNREADABLE or not out or out[-1] != UNREADABLE:
            out.append(piece.text)
    return " ".join(out)


def ocr_words(page: Any, number: int, folder: Path) -> list[Piece]:
    """OCR one page, or read the result saved by an earlier run.

    Tesseract is pointed at this project's own language file, so nothing is installed and the
    English set-up that the published results depend on is not touched.
    """
    cfg = load_config()
    dpi = int(cfg.get("public_docs.ocr_dpi"))
    saved = folder / f"p{number}.tsv"
    if not saved.exists():
        folder.mkdir(parents=True, exist_ok=True)
        import pymupdf

        picture = folder / f"p{number}.png"
        page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).save(picture)
        subprocess.run(
            ["tesseract", str(picture), str(folder / f"p{number}"),
             "--tessdata-dir", str(cfg.path_for("public_docs_tessdata")),
             "-l", str(cfg.get("public_docs.ocr_lang")), "--dpi", str(dpi),
             "-c", "tessedit_create_tsv=1"],
            check=True, capture_output=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            timeout=int(cfg.get("masking.ocr_timeout_s")),
        )
    scale = 72 / dpi
    words = []
    with saved.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["level"] != "5" or not row["text"].strip():
                continue
            x, y, w, h = (int(row[k]) * scale for k in ("left", "top", "width", "height"))
            words.append(Piece(row["text"].strip(), "ocr", x, x + w, y, y + h, y + h,
                               confidence=float(row["conf"])))
    return words


def page_lines(page: Any, number: int, folder: Path) -> list[list[Piece]]:
    """The printed lines of one Hindi page, with figures only where their place is certain."""
    import pymupdf

    cfg = load_config()
    picture = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
    scale, contrast = 150 / 72, int(cfg.get("public_docs.min_ink_contrast"))

    def visible(piece: Piece) -> bool:
        x0, x1 = (min(max(int(v * scale), 0), picture.width - 1) for v in (piece.x0, piece.x1))
        y0, y1 = (min(max(int(v * scale), 0), picture.height - 1) for v in (piece.top, piece.bottom))
        shades = [s for y in range(y0, y1 + 1)
                  for s in picture.samples[y * picture.stride + x0:y * picture.stride + x1 + 1]]
        return bool(shades) and max(shades) - min(shades) >= contrast

    return merge(
        stored_pieces(page), ocr_words(page, number, folder), visible=visible,
        pictures=[tuple(i["bbox"]) for i in page.get_image_info()],
        min_overlap=float(cfg.get("public_docs.min_overlap")),
        line_gap=float(cfg.get("public_docs.line_gap_pt")),
    )
