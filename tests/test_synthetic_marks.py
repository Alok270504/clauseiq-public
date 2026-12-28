"""Generated documents can never be taken for real ones.

Two things are held to here: every Aadhaar number starts with 0 or 1, which UIDAI never issues,
and every page of every document is marked SYNTHETIC, scans included.
"""

from __future__ import annotations

import random
import re
import sys
from datetime import date
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")
from PIL import Image  # noqa: E402

from clauseiq import verhoeff  # noqa: E402
from clauseiq.ingest.ocr import read_words, select_engine  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _corpus_docs as docs  # noqa: E402
from _corpus_people import build_people, make_aadhaar  # noqa: E402
from generate_corpus import has_text_layer, to_scanned_pdf  # noqa: E402
from generate_holdout import make_unissued_aadhaar  # noqa: E402

AS_OF = date(2026, 10, 5)
EVERY_KIND = [(kind, defect) for kind, defects in docs.APPLICABLE_DEFECTS.items()
              for defect in (None, *defects)]


@pytest.fixture(scope="module")
def people():
    docs.set_as_of(AS_OF)
    return build_people(200, seed=7, as_of=AS_OF)


def pictures(pdf_bytes: bytes, dpi: int = 100) -> list[Image.Image]:
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        shots = [page.get_pixmap(dpi=dpi) for page in pdf]
    return [Image.frombytes("RGB", (s.width, s.height), s.samples) for s in shots]


def pale_share(page: Image.Image) -> float:
    """How much of the middle of the page is the pale grey of the big letters."""
    middle = page.convert("L").crop((page.width // 8, page.height // 8,
                                     page.width * 7 // 8, page.height * 7 // 8))
    counts = middle.histogram()
    return sum(counts[205:236]) / (middle.width * middle.height)


def ink(page: Image.Image, top: float, bottom: float) -> int:
    """Dark pixels in a strip across the page."""
    strip = page.convert("L").crop((0, int(page.height * top), page.width, int(page.height * bottom)))
    return sum(strip.histogram()[:110])


def test_no_generated_aadhaar_number_could_be_real(people):
    rng = random.Random(3)
    good = [p.aadhaar for p in people] + [make_aadhaar(rng) for _ in range(500)]
    bad = [make_aadhaar(rng, valid_checksum=False) for _ in range(500)]
    holdout = [make_unissued_aadhaar(rng) for _ in range(500)]
    for number in good + bad + holdout:
        assert re.fullmatch(r"[01]\d{11}", number), "a number UIDAI could issue"
    # The checksum rule still has something to check.
    assert all(verhoeff.passes(n) for n in good + holdout) and not any(map(verhoeff.passes, bad))


@pytest.mark.parametrize("kind,defect", EVERY_KIND)
def test_every_page_is_marked_synthetic(people, kind, defect):
    pdf_bytes = docs.build(kind, people[11], random.Random(5), defect)[0]
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        texts = [page.get_text() for page in pdf]
    assert texts
    for text, picture in zip(texts, pictures(pdf_bytes), strict=True):
        assert text.count(docs.SYNTHETIC_LINE) == 1, "the line at the bottom"
        assert ink(picture, 0, 0.045) > 200, "the line at the top"
        assert pale_share(picture) > 0.02, "the pale letters across the page"
        for number in re.findall(r"(?<!\d)\d{4} ?\d{4} ?\d{4}(?!\d)", text):
            assert number[0] in "01"


def test_an_unmarked_page_would_be_noticed(people, monkeypatch):
    """The check above has to be able to fail."""
    monkeypatch.setattr(docs, "mark_synthetic", lambda pdf_bytes: pdf_bytes)
    pdf_bytes = docs.build("kyc_pan", people[0], random.Random(5), None)[0]
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        assert "SYNTHETIC" not in pdf[0].get_text()
    [picture] = pictures(pdf_bytes)
    assert pale_share(picture) < 0.02 and ink(picture, 0, 0.045) == 0


@pytest.mark.parametrize("kind", ["kyc_aadhaar", "loan_agreement"])
def test_a_scan_carries_the_marks_too(people, kind):
    scan = to_scanned_pdf(docs.build(kind, people[2], random.Random(5), None)[0], random.Random(9))
    assert not has_text_layer(scan)
    for page in pictures(scan, dpi=200):
        assert pale_share(page) > 0.02
        if select_engine() != "none":
            strips = (page.crop((0, 0, page.width, page.height // 18)),
                      page.crop((0, page.height * 17 // 18, page.width, page.height)))
            for strip in strips:
                assert "SYNTHETIC" in " ".join(w.text for w in read_words(strip)).upper()
