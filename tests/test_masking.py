"""Aadhaar numbers in page images and saved PDFs. A failure here is a privacy leak.

Most of these run real OCR on small pages drawn on the spot. Whether a number is gone is not
judged by OCR, which is the thing being tested. Each page is drawn twice with different
digits, and every pixel that differs between the two must have been painted over.

All numbers start with 0 or 1, which UIDAI never issues.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pymupdf = pytest.importorskip("pymupdf")
from PIL import Image  # noqa: E402

from clauseiq.ingest import ingest_pdf, masking  # noqa: E402
from clauseiq.ingest import pdf as pdf_module  # noqa: E402
from clauseiq.ingest.masking import find_numbers, mask_page  # noqa: E402
from clauseiq.ingest.ocr import Word, select_engine  # noqa: E402

pytestmark = pytest.mark.skipif(select_engine() == "none", reason="no OCR engine installed")

NUMBER = "1047 3825 6193"
OTHER = "0000 0000 6193"            # the same last four, so only the hidden digits differ
CARD = ("Government of India", "Name : Gayathri Lanka", "Date of Birth : 02/02/1983", "Female")
FORM = ("PERSONAL LOAN APPLICATION", "Applicant : Gayathri Lanka",
        "The applicant has supplied the identity document shown below.",
        "Branch : Dindigul   Officer : S. Kumar")


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def draw(lines, *, size=(420, 300), top=40, fontsize=11) -> "pymupdf.Document":
    doc = pymupdf.open()
    page = doc.new_page(width=size[0], height=size[1])
    for i, line in enumerate(lines):
        page.insert_text((40, top + i * fontsize * 2), line, fontsize=fontsize)
    return doc


def picture(doc) -> Image.Image:
    pixels = doc[0].get_pixmap(dpi=200)
    return Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)


def card(number: str) -> Image.Image:
    return picture(draw([*CARD, number], size=(250, 150), top=28))


def paste(items, lines=FORM, size=(420, 420)) -> Image.Image:
    """A form with pictures stuck on it, each given as ``(image, position, degrees)``."""
    page = picture(draw(lines, size=size))
    for image, at, angle in items:
        turned = image.convert("RGBA").rotate(angle, expand=True, resample=Image.BICUBIC)
        page.paste(turned, at, turned)
    return page


def as_pdf(image: Image.Image) -> bytes:
    """An image-only PDF, as a scanner makes."""
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=image.width * 72 / 200, height=image.height * 72 / 200)
    page.insert_image(page.rect, stream=buffer.getvalue())
    return doc.tobytes()


def grey(image: Image.Image):
    return np.asarray(image.convert("L")).astype(int)


def hidden_share(make, masked: Image.Image) -> float:
    """How much of the first eight digits has been painted over."""
    original = grey(make(NUMBER))
    digits = np.abs(original - grey(make(OTHER))) > 60
    assert digits.sum() > 200, "the two drawings do not differ, so this proves nothing"
    return float((grey(masked) != original)[digits].mean())


# ---------------------------------------------------------------------------
# Finding and covering
# ---------------------------------------------------------------------------

def boxes(number: str, label: str = "Aadhaar No.", each: int = 1, left: int = 130) -> Image.Image:
    """A scanned form with ``each`` digits per printed box."""
    doc = draw(["CUSTOMER KYC APPLICATION FORM", "Name of applicant : Gayathri Lanka", label],
               size=(420, 200))
    digits = number.replace(" ", "")
    for i in range(0, 12, each):
        x = left + i // each * (18 if each == 1 else 64)
        doc[0].draw_rect(pymupdf.Rect(x, 73, x + (16 if each == 1 else 44), 91), width=0.8)
        doc[0].insert_text((x + (5 if each == 1 else 10), 86), digits[i:i + each], fontsize=10)
    return picture(doc)


def table(number: str) -> Image.Image:
    """A member list whose narrow first column wraps the number onto a second line."""
    doc = draw([], size=(420, 200))
    for x, rows in ((40, ("Aadhaar", "No", number[:9], number[10:])),
                    (110, ("Name of the member", "", "Ravi Kumar", "12 Main Road")),
                    (260, ("Relation", "", "Self", ""))):
        for i, text in enumerate(rows):
            doc[0].insert_text((x, 40 + 12 * i), text, fontsize=10)
    return picture(doc)


def tight_card(number: str) -> Image.Image:
    """Small print with ordinary line spacing, so the lines run into one block of ink."""
    doc = draw([], size=(200, 90))
    for i, line in enumerate((*CARD, number)):
        doc[0].insert_text((14, 18 + 13 * i), line, fontsize=9)
    return picture(doc)


def typewritten(number: str) -> Image.Image:
    """Typewriter print, where a space is as wide as a digit. The checksum fails, as it does
    when OCR misreads a digit, so only the look of the number is left to go by."""
    doc = draw(FORM[:2])
    doc[0].insert_text((40, 100), "Ref " + number[:-1] + "4", fontsize=11, fontname="cour")
    return picture(doc)


def on(paper, ink=(0, 0, 0)):
    """The card in other colours, as on tinted stock or in poor light."""
    def make(number: str) -> Image.Image:
        share = grey(card(number))[:, :, None] / 255
        return Image.fromarray(
            (np.array(paper) * share + np.array(ink) * (1 - share)).astype("uint8"))
    return make


class TestCovering:
    @pytest.mark.parametrize("name,make", [
        ("card", card),
        ("on its side", lambda n: card(n).rotate(90, expand=True)),
        ("upside down", lambda n: card(n).rotate(180)),
        ("pasted on a form", lambda n: paste([(card(n), (100, 420), 0)])),
        ("pasted on its side", lambda n: paste([(card(n), (100, 380), 90)])),
        ("pasted at a slant", lambda n: paste([(card(n), (100, 420), 14)])),
        ("printed twice", lambda n: paste([(card(n), (60, 330), 0), (card(n), (760, 330), 270)])),
        ("one digit per box", lambda n: picture(draw(
            [*FORM[:2], "ID No   " + "   ".join(n.replace(" ", ""))]))),
        ("no spaces", lambda n: picture(draw([*FORM[:2], "Ref " + n.replace(" ", "")]))),
        ("white on dark", lambda n: Image.eval(card(n), lambda v: 255 - v)),
    ])
    def test_no_hidden_digit_is_left(self, name, make):
        result = mask_page(make(NUMBER))
        assert result.status == "masked", (name, result.reason)
        assert hidden_share(make, result.image) > 0.97, name
        assert find_numbers(result.image) == []

    @pytest.mark.parametrize("name,make", [
        ("photo in poor light", lambda n: paste([(on((120, 118, 110), (12, 12, 12))(n), (100, 420), 0)])),
        ("black on blue", lambda n: paste([(on((70, 120, 170))(n), (100, 420), 0)])),
        ("light grey ink", lambda n: paste([(on((255, 255, 255), (160, 160, 160))(n), (100, 420), 14)])),
        ("close lines at a slant", lambda n: paste([(tight_card(n), (160, 420), 12)])),
        ("digits in boxes", boxes),
        ("digits in boxes, other label", lambda n: boxes(n, "ID No")),
        ("three boxes of four", lambda n: boxes(n, "ID No", each=4)),
        ("wrapped in a table cell", table),
        ("typewriter print", typewritten),
    ])
    def test_ordinary_paperwork_that_used_to_leak(self, name, make):
        """Each of these was once stored in full and reported as clean."""
        result = mask_page(make(NUMBER))
        assert result.status != "clean", name
        assert hidden_share(make, result.image) > 0.95, name
        assert find_numbers(result.image) == []

    def test_the_last_four_and_everything_else_stay_readable(self):
        result = mask_page(card(NUMBER))
        text = " ".join(w.text for w in masking.read_words(result.image))
        for expected in ("6193", "Gayathri", "02/02/1983", "XXXX"):
            assert expected in text
        # Outside the number's own line nothing at all has changed.
        line = grey(card(NUMBER)) != grey(card(OTHER))
        top = np.where(line.any(axis=1))[0].min() - 20
        assert (grey(result.image)[:top] == grey(card(NUMBER))[:top]).all()

    def test_a_qr_code_holding_the_number_is_covered(self):
        content = (f'<PrintLetterBarcodeData uid="{NUMBER.replace(" ", "")}" name="Gayathri Lanka" '
                   'gender="F" yob="1983" co="D/O: Ramesh Lanka" house="213C" street="Muni Ganj" '
                   'vtc="Dindigul" dist="Dindigul" state="Tamil Nadu" pc="607733"/>')
        raw = pymupdf.Pixmap("raw", pymupdf.mupdf.fz_new_barcode_pixmap(
            pymupdf.mupdf.FZ_BARCODE_QRCODE, content, 0, 2, 1, 0))
        code = Image.frombytes("L", (raw.width, raw.height), raw.samples).resize((236, 236))
        page = paste([(code, (500, 500), 0)])
        assert find_numbers(page) == ["XXXX XXXX 6193"]
        result = mask_page(page)
        assert result.status == "masked" and find_numbers(result.image) == []

    def test_masking_a_masked_page_changes_nothing(self):
        """The privacy check reads our own output, and an exported copy may be uploaded again."""
        once = mask_page(card(NUMBER)).image
        again = mask_page(once)
        assert again.status == "clean"
        assert (grey(again.image) == grey(once)).all()


class TestWithholding:
    """If the number cannot be located, the page is not stored or shown."""

    def _placeholder(self, result, original):
        assert result.status == "withheld" and result.reason
        assert result.image.size == original.size
        # Compared with a placeholder made from nothing, so none of the page can be in it.
        blank = masking.withhold(original.size, "").image
        assert (grey(result.image) == grey(blank)).all()

    def test_a_card_whose_number_cannot_be_read(self, monkeypatch):
        page = card(NUMBER)
        words = [w for w in masking.read_words(page) if not any(c.isdigit() for c in w.text)]
        monkeypatch.setattr(masking, "read_words", lambda image: words)
        self._placeholder(mask_page(page), page)

    def test_a_labelled_number_that_reads_as_nonsense(self, monkeypatch):
        page = picture(draw([*FORM[:2], f"Aadhaar No : {NUMBER}"]))
        label = [w for w in masking.read_words(page) if not any(c.isdigit() for c in w.text)]
        x0, y0, _, y1 = next(w.box for w in label if w.text.startswith("Aadhaar"))
        scraps = [Word(t, 0.2, (x0 + 300 + 60 * i, y0, x0 + 350 + 60 * i, y1))
                  for i, t in enumerate(("lO4", "7E", "38Z5", "6l"))]
        monkeypatch.setattr(masking, "read_words", lambda image: label + scraps)
        self._placeholder(mask_page(page), page)

    def test_without_an_ocr_engine(self, monkeypatch):
        def nothing(image):
            raise RuntimeError("no OCR engine is available")

        monkeypatch.setattr(masking, "read_words", nothing)
        page = card(NUMBER)
        self._placeholder(mask_page(page), page)
        with pytest.raises(RuntimeError):
            find_numbers(page)              # the privacy check must not report a pass

    def test_a_number_that_keeps_coming_back(self, monkeypatch):
        page = card(NUMBER)
        words = masking.read_words(page)
        monkeypatch.setattr(masking, "read_words", lambda image: words)
        self._placeholder(mask_page(page), page)


    def test_a_page_too_blurred_to_read(self):
        from PIL import ImageFilter

        page = picture(draw([*FORM, *CARD, f"Reference {NUMBER}"], size=(420, 300)))
        for blur in (4, 6):                 # scattered nonsense, then no words at all
            assert mask_page(page.filter(ImageFilter.GaussianBlur(blur))).status == "withheld"
        assert mask_page(Image.new("RGB", page.size, (250, 250, 250))).status == "clean"


class TestNotHidingTooMuch:
    @pytest.mark.parametrize("scanned", [False, True])
    def test_amounts_in_a_table_stay_visible(self, ingest, scanned):
        """They were run together and taken for numbers. An upload is kept only as its masked
        copy, so what is painted over is gone for good."""
        doc = draw(["REPAYMENT SCHEDULE", "No    Principal    Interest    Instalment"])
        for i in range(8):
            for x, value in ((40, i + 1), (90, 5561 + 47 * i), (160, 1500 - 47 * i), (230, 7061)):
                doc[0].insert_text((x, 90 + 14 * i), str(value), fontsize=10)
        page = picture(doc)
        result, stored = ingest(as_pdf(page) if scanned else doc.tobytes())
        assert result.pages[0].image_status == "clean"

    @pytest.mark.parametrize("scanned", [False, True])
    def test_a_kyc_form_without_a_number_is_not_hidden(self, ingest, scanned):
        doc = draw(["KYC APPLICATION FORM", "Date of Birth : 02/02/1983     Male [ ]  Female [x]",
                    "Letter issued by the Unique Identification Authority of India [ ]",
                    "Account No : 98765432101"])
        result, _ = ingest(as_pdf(picture(doc)) if scanned else doc.tobytes())
        assert result.pages[0].image_status == "clean", result.pages[0].image_note

    def test_an_account_number_in_boxes_stays_visible(self):
        page = boxes("501001234567", "Account No.")
        assert (grey(mask_page(page).image) == grey(page)).all()

    @pytest.mark.parametrize("lines", [
        ("CONSENT FOR e-KYC", "I agree that the bank may use my Aadhaar for",
         "authentication with UIDAI. Date : 04/03/2024"),
        ("DOCUMENTS ACCEPTED", "1. Passport   2. Aadhaar card issued by the",
         "Unique Identification Authority of India"),
        ("ACCOUNT OPENING FORM", "Aadhaar No : ____________", "Mobile No : 98765 43210"),
        ("ACCOUNT OPENING FORM", "Aadhaar No : ____________   Mobile No : 98765 43210"),
        (*CARD, "XXXX XXXX 6193"),
    ])
    def test_mentioning_aadhaar_is_not_enough(self, lines):
        page = picture(draw(lines))
        result = mask_page(page)
        assert result.status == "clean", result.reason
        assert (grey(result.image) == grey(page)).all()

    def test_one_bad_look_does_not_hide_an_account_number(self):
        """The page is read more than once, and one look read this number at 17%."""
        box = (767, 773, 936, 795)
        reading = masking._Reading([Word("4138721489", 0.17, box)], 0, (1654, 2339))
        assert masking._doubtful_rows(reading, [], []) != []
        assert masking._doubtful_rows(reading, [], [box]) == []          # another was sure
        labelled = masking._Reading(
            [Word("Loan", 0.9, (300, 773, 360, 795)), *reading.words], 0, reading.size)
        assert masking._doubtful_rows(labelled, [], []) == []

    def test_a_badly_read_word_stays_visible(self, monkeypatch):
        """Covering it would hide exactly what sent the document to a reviewer."""
        page = picture(draw([*FORM, "IFSC Code : HDFC0G10L73"]))
        words = [
            Word(w.text, 0.3 if w.text.startswith("HDFC") else w.confidence, w.box)
            for w in masking.read_words(page)
        ]
        monkeypatch.setattr(masking, "read_words", lambda image: words)
        assert mask_page(page).status == "clean"


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------

@pytest.fixture
def ingest(isolated_data, tmp_path):
    """Ingest PDF bytes with every folder redirected. Returns the document and page image."""
    def run(content: bytes, name: str = "doc", **options):
        path = tmp_path / f"{name}.pdf"
        path.write_bytes(content)
        doc = ingest_pdf(path, **options)
        stored = isolated_data / "pages" / doc.doc_id / "page_001.jpg"
        return doc, Image.open(stored) if stored.exists() else None

    return run


class TestIngestion:
    def test_a_digital_page(self, ingest):
        doc, stored = ingest(draw([*CARD, NUMBER]).tobytes())
        assert doc.pages[0].image_status == "masked"
        assert find_numbers(stored) == []
        assert not doc.used_ocr and doc.pages[0].ocr_engine is None

    def test_a_scanned_page(self, ingest):
        doc, stored = ingest(as_pdf(card(NUMBER)))
        assert doc.used_ocr and doc.pages[0].image_status == "masked"
        assert find_numbers(stored) == []
        assert doc.aadhaar_checksum_valid is True

    def test_a_card_pasted_into_a_page_that_has_its_own_text(self, ingest):
        """No text layer holds this number, and OCR never used to run on such a page."""
        doc = draw(FORM * 3, size=(420, 560))
        buffer = io.BytesIO()
        card(NUMBER).save(buffer, "PNG")
        doc[0].insert_image(pymupdf.Rect(60, 350, 310, 500), stream=buffer.getvalue())
        result, stored = ingest(doc.tobytes())
        assert not result.used_ocr
        assert result.pages[0].image_status == "masked"
        assert find_numbers(stored) == []

    @pytest.mark.parametrize("change", [
        lambda p: p.set_rotation(90), lambda p: p.set_rotation(180),
        lambda p: p.set_cropbox(pymupdf.Rect(20, 20, 400, 280)),
    ])
    def test_rotated_and_cropped_pages(self, ingest, change):
        doc = draw([*CARD, NUMBER])
        change(doc[0])
        result, stored = ingest(doc.tobytes())
        assert result.pages[0].image_status == "masked"
        assert find_numbers(stored) == []

    def test_a_scan_with_its_own_text_layer(self, ingest):
        """The scanner's reading of the boxes is wrong, and used to pass for proof."""
        doc = pymupdf.open(stream=as_pdf(boxes(NUMBER)))
        page = doc[0]
        page.insert_text((40, 84), "Aadhaar No. [1 Jo l4 [7s ]elzfsfel", fontsize=10, render_mode=3)
        page.insert_text((40, 40), "CUSTOMER KYC APPLICATION FORM " * 2, fontsize=5, render_mode=3)
        result, stored = ingest(doc.tobytes())
        assert not result.used_ocr
        assert hidden_share(boxes, stored.resize(boxes(NUMBER).size)) > 0.95
        assert result.pages[0].image_status != "clean"

    @pytest.mark.parametrize("rotation", [90, 180, 270])
    def test_digits_in_boxes_on_a_rotated_page(self, ingest, rotation):
        doc = draw([*FORM[:2], "Aadhaar No"])
        for i, digit in enumerate(NUMBER.replace(" ", "")):
            doc[0].insert_text((130 + 18 * i, 84), digit, fontsize=10)
        doc[0].set_rotation(rotation)
        result, stored = ingest(doc.tobytes())
        assert "XXXX XXXX 6193" in result.full_text
        assert result.pages[0].image_status == "masked"

    @pytest.mark.parametrize("save_images", [True, False])
    def test_a_number_wrapped_in_a_table_cell_is_hidden_in_the_text_too(self, ingest, save_images):
        doc = draw(["GROUP INSURANCE MEMBER LIST", "Aadhaar No   Name of the applicant"])
        for x, y, text in ((40, 90, "1047 3825"), (40, 102, "6193"), (110, 90, "Ravi Kumar"),
                           (110, 102, "12 Main Road")):
            doc[0].insert_text((x, y), text, fontsize=10)
        result, _ = ingest(doc.tobytes(), save_images=save_images)
        assert "XXXXXXXX Ravi Kumar" in result.full_text.replace("XXXX XXXX", "XXXXXXXX")
        assert "3825" not in result.full_text and "6193" in result.full_text
        assert result.aadhaar_checksum_valid is True

    def test_an_older_unmasked_image_is_replaced(self, ingest, isolated_data, monkeypatch):
        old = isolated_data / "pages" / "doc" / "page_001.jpg"
        old.parent.mkdir(parents=True)
        card(NUMBER).save(old)
        monkeypatch.setattr(masking, "read_words", lambda image: 1 / 0)
        doc, stored = ingest(draw([*CARD, NUMBER]).tobytes())
        assert doc.pages[0].image_status == "withheld"
        monkeypatch.undo()
        assert find_numbers(stored) == []

    def test_ocr_for_extraction_reads_the_untouched_page(self, ingest, monkeypatch):
        """Masking first would change the text the model sees, and every measured result."""
        seen = []
        real = pdf_module.ocr_image

        def spy(image, lang):
            seen.append(grey(image))
            return real(image, lang)

        monkeypatch.setattr(pdf_module, "ocr_image", spy)
        content = as_pdf(card(NUMBER))
        with_images, _ = ingest(content)
        without, _ = ingest(content, save_images=False)
        assert (seen[0] == seen[1]).all()
        assert (seen[0] == grey(picture(pymupdf.open(stream=content)))).all()
        assert with_images.full_text == without.full_text
        assert with_images.mean_ocr_confidence == without.mean_ocr_confidence

    def test_a_huge_page_is_rendered_smaller(self, ingest):
        doc = pymupdf.open()
        doc.new_page(width=14400, height=14400).insert_text((400, 4000), "Notice", fontsize=1500)
        image = pdf_module._render(doc[0], 200, 40)
        assert image.width * image.height <= 41e6

    def test_a_password_protected_file_is_reported(self, ingest):
        locked = draw([*CARD, NUMBER]).tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
        doc, stored = ingest(locked)
        assert stored is None and doc.pages == []
        assert any("password" in e for e in doc.errors)

    def test_a_hidden_page_goes_to_a_human(self):
        from clauseiq.schemas import ExtractedDocument, ExtractedField, PageSignals
        from clauseiq.scoring import score_document

        def scored(status):
            return score_document(ExtractedDocument(
                doc_id="d", source_path="d.pdf", doc_type="kyc_pan",
                pages=[PageSignals(page_number=2, image_status=status, image_note="reasons")],
                fields=[ExtractedField(name="x", value="y", llm_confidence=1.0,
                                       validation_status="pass")],
            ))

        assert not scored("masked").requires_review
        assert not scored(None).requires_review             # artifacts from before this change
        assert scored("withheld").review_reasons == ["page 2 is hidden: reasons"]


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from clauseiq.api.app import create_app

    return TestClient(create_app(), base_url="http://localhost:8000")


def loaded_pdf() -> bytes:
    """A PDF that carries the number everywhere a PDF can."""
    doc = draw([*CARD, NUMBER])
    page = doc[0]
    page.add_text_annot((300, 60), f"checked {NUMBER}")
    box = pymupdf.Widget()
    box.field_name, box.field_type = "uid", pymupdf.PDF_WIDGET_TYPE_TEXT
    box.rect, box.field_value = pymupdf.Rect(40, 230, 240, 250), NUMBER
    page.add_widget(box)
    doc.embfile_add("original.txt", NUMBER.encode())
    doc.set_metadata({"title": NUMBER, "author": "A. Clerk"})
    return doc.tobytes()


class TestUploads:
    def _upload(self, client, content, name="card.pdf"):
        return client.post("/extract", files={"file": (name, content, "application/pdf")})

    def test_only_a_masked_copy_is_kept(self, client, isolated_data):
        content = loaded_pdf()
        r = self._upload(client, content)
        assert r.status_code == 200, r.text
        [saved] = (isolated_data / "out" / "uploads").iterdir()
        assert saved.stem == r.json()["doc_id"] and saved.stem.startswith("card_")
        assert content not in [p.read_bytes() for p in isolated_data.rglob("*") if p.is_file()]

        copy = pymupdf.open(str(saved))
        assert copy.page_count == 1
        assert find_numbers(picture(copy)) == []
        assert copy[0].get_text() == "" and not list(copy[0].annots()) + list(copy[0].widgets())
        assert copy.embfile_count() == 0
        assert not copy.metadata["title"] and not copy.metadata["author"]

    def test_the_original_can_be_recognised_later(self, client, isolated_data):
        content = loaded_pdf()
        body = self._upload(client, content).json()
        digest = hashlib.sha256(content).hexdigest()
        assert body["source_sha256"] == digest
        # In the audit log as well, where it cannot be changed afterwards.
        [entry] = client.get("/audit").json()
        assert entry["payload"]["source_sha256"] == digest
        [saved] = (isolated_data / "out" / "uploads").iterdir()
        assert hashlib.sha256(saved.read_bytes()).hexdigest() != digest

    def test_two_uploads_with_one_name_are_kept_apart(self, client, isolated_data):
        """The second used to replace the first one's page image, saved copy and queue entry,
        so a reviewer who opened the first person's document was shown the second's page."""
        def page(body: dict) -> bytes:
            return client.get(f"/documents/{body['doc_id']}/pages/1").content

        first = self._upload(client, draw(FORM).tobytes(), "scan.pdf").json()
        before = page(first)
        other = [line.replace("Gayathri Lanka", "Advik Maharaj") for line in FORM]
        second = self._upload(client, draw(other).tobytes(), "scan.pdf").json()

        assert page(first) == before != page(second)
        assert len(list((isolated_data / "out" / "uploads").iterdir())) == 2
        client.post(f"/documents/{second['doc_id']}/approve", json={"actor": "asha"})
        stored = {d["doc_id"]: d for d in client.get("/documents").json()}
        assert stored[second["doc_id"]]["status"] == "approved"
        assert stored[first["doc_id"]]["status"] != "approved"
        assert stored[first["doc_id"]]["artifact"]["source_sha256"] == first["source_sha256"]

    def test_the_same_file_uploaded_twice_is_two_documents(self, client, isolated_data):
        content = draw(FORM).tobytes()
        ids = {self._upload(client, content, "scan.pdf").json()["doc_id"] for _ in range(2)}
        assert len(ids) == 2 and all(i.startswith("scan_") for i in ids)

    @pytest.mark.parametrize("name", ["a" * 251, "\u0906" * 80])
    def test_a_long_file_name_still_fits(self, client, isolated_data, name):
        """The part added to keep uploads apart must not push the name past 255 bytes."""
        assert self._upload(client, draw(FORM).tobytes(), f"{name}.pdf").status_code == 200

    def test_a_large_upload_never_reaches_a_temporary_file(
        self, client, isolated_data, monkeypatch
    ):
        import tempfile

        def refuse(*args, **kwargs):
            raise AssertionError("the original was written to a temporary file")

        monkeypatch.setattr(tempfile, "TemporaryFile", refuse)
        doc = draw(FORM)
        doc.embfile_add("padding.bin", np.random.default_rng(0).bytes(3_000_000))
        content = doc.tobytes()
        assert len(content) > 2_000_000
        assert self._upload(client, content).status_code == 200

    def test_the_demo_refuses_an_upload_without_reading_or_storing_it(
        self, isolated_data, monkeypatch
    ):
        """It used to save the file first and refuse afterwards."""
        from fastapi.testclient import TestClient

        from clauseiq import service
        from clauseiq.api.app import create_app
        from clauseiq.config import load_config

        monkeypatch.setitem(load_config().data["demo"], "enabled", True)
        monkeypatch.setattr(service, "extract_upload", lambda *a, **k: 1 / 0)
        r = self._upload(TestClient(create_app(), base_url="http://localhost:8000"), loaded_pdf())
        assert r.status_code == 403 and r.json()["read_only"] is True
        assert not [p for p in isolated_data.rglob("*") if p.is_file()]


# ---------------------------------------------------------------------------
# The privacy check
# ---------------------------------------------------------------------------

@pytest.fixture
def check(repo_root, monkeypatch, capsys):
    """Run scripts/check_privacy.py on some paths. Returns ``(exit_code, output)``."""
    import sys

    monkeypatch.syspath_prepend(str(repo_root / "scripts"))
    import check_privacy

    def run(*paths) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["check_privacy.py", *map(str, paths)])
        code = check_privacy.main()
        return code, capsys.readouterr().out

    return run


class TestPrivacyCheck:
    def test_it_finds_a_number_wherever_one_can_hide(self, check, tmp_path):
        card(NUMBER).save(tmp_path / "image.jpg", quality=85)
        card(NUMBER).rotate(90, expand=True).save(tmp_path / "turned.png")
        (tmp_path / "scan.pdf").write_bytes(as_pdf(card(NUMBER)))
        attached = draw(["Nothing to see"])
        attached.embfile_add("a.txt", NUMBER.encode())
        (tmp_path / "attached.pdf").write_bytes(attached.tobytes())
        (tmp_path / "notes.txt").write_text(f"card {NUMBER}")
        (tmp_path / f"scan_{NUMBER}.txt").write_text("nothing inside")
        db = sqlite3.connect(tmp_path / "queue.db")
        db.execute("CREATE TABLE t (v TEXT)")
        db.execute("INSERT INTO t VALUES (?)", (NUMBER,))
        db.commit()
        db.close()

        code, out = check(tmp_path)
        assert code == 1
        for name in ("image.jpg", "turned.png", "scan.pdf", "attached.pdf", "notes.txt",
                     "in its name", "queue.db"):
            assert name in out, f"{name} was missed"
        assert "3825" not in out, "the check printed the number it found"

    def test_it_passes_what_the_masker_produces(self, check, ingest, isolated_data, tmp_path):
        copy = isolated_data / "out" / "uploads" / "card.pdf"
        ingest_pdf(copy, content=loaded_pdf(), masked_copy=True)
        code, out = check(isolated_data)
        assert code == 0 and "PASS" in out, out

    def test_not_being_able_to_look_is_a_failure(self, check, tmp_path, monkeypatch):
        card(NUMBER).save(tmp_path / "image.jpg")
        (tmp_path / "broken.pdf").write_bytes(b"not a PDF, but it has a /Page stream in it")
        monkeypatch.setattr(masking, "read_words", lambda image: 1 / 0)
        code, out = check(tmp_path)
        assert code == 1 and "2 file(s) could not be checked" in out

    def test_an_empty_stub_is_noted_and_does_not_fail(self, check, tmp_path):
        (tmp_path / "stub.pdf").write_bytes(b"%PDF-1.4 stub")     # what an old test left behind
        code, out = check(tmp_path)
        assert code == 0 and "stub.pdf is not a readable PDF" in out

    def test_hash_names_are_not_mistaken_for_numbers(self, check, tmp_path):
        (tmp_path / "9b528a54d713495810628e265bea0e38d19056f3c92d62103cc26cfd109347c0.json"
         ).write_text(json.dumps({"latency_s": 43.123456789010}))
        assert check(tmp_path)[0] == 0


class TestReviewedFalseAlarms:
    """A hit is ignored only when the file, its contents, and every hit's place and count match."""

    TEXT = f"first line\nref {NUMBER}\n"

    @pytest.fixture
    def listed(self, check, tmp_path, monkeypatch):
        """Make ``tmp_path`` the project, and list a file in it as reviewed."""
        import check_privacy

        monkeypatch.setattr(check_privacy, "REPO_ROOT", tmp_path)
        (tmp_path / "data").mkdir()

        def add(name: str, *found: tuple[str, int], shown: str = "XXXX XXXX 6193", **changes) -> None:
            entry = {
                "file": name,
                "sha256": hashlib.sha256((tmp_path / name).read_bytes()).hexdigest(),
                "hits": sum(times for _, times in found),
                "found": [{"where": where, "shown": shown, "times": times} for where, times in found],
                "reason": "A made-up reference.", **changes,
            }
            (tmp_path / check_privacy.REVIEWED).write_text(json.dumps({"files": [entry]}))

        return add

    def test_a_listed_hit_passes_and_is_still_shown(self, check, listed, tmp_path):
        (tmp_path / "a.txt").write_text(self.TEXT)
        listed("a.txt", ("line 2", 1))
        code, out = check(tmp_path)
        assert code == 0 and "FAIL" not in out
        assert "IGNORED: 1 reviewed false alarm(s)" in out and "A made-up reference." in out
        assert "a.txt line 2: XXXX XXXX 6193" in out and "3825" not in out
        assert "apart from the 1 reviewed false alarm(s)" in out

    def test_a_changed_file_fails(self, check, listed, tmp_path):
        """Even when the same number is still in the same place."""
        (tmp_path / "a.txt").write_text(self.TEXT)
        listed("a.txt", ("line 2", 1))
        (tmp_path / "a.txt").write_text(self.TEXT + "one more line\n")
        code, out = check(tmp_path)
        assert code == 1 and "IGNORED" not in out
        assert "a.txt is on the reviewed list, but the file has changed" in out

    def test_an_extra_hit_in_a_listed_file_fails(self, check, listed, tmp_path):
        """The SHA-256 is right here, so only the count and the places can catch it."""
        (tmp_path / "a.txt").write_text(self.TEXT + f"and {NUMBER}\n")
        listed("a.txt", ("line 2", 1))
        code, out = check(tmp_path)
        assert code == 1 and "IGNORED" not in out
        assert "FAIL: 2 unmasked" in out, "none of the file's hits may be ignored"

    @pytest.mark.parametrize("found", [[("line 1", 1)], [("line 2", 2)]])
    def test_another_place_or_count_fails(self, check, listed, tmp_path, found):
        (tmp_path / "a.txt").write_text(self.TEXT)
        listed("a.txt", *found)
        code, out = check(tmp_path)
        assert code == 1 and "IGNORED" not in out

    def test_another_number_in_the_listed_place_fails(self, check, listed, tmp_path):
        (tmp_path / "a.txt").write_text(self.TEXT)
        listed("a.txt", ("line 2", 1), shown="XXXX XXXX 0000")
        assert check(tmp_path)[0] == 1

    def test_an_unlisted_file_fails(self, check, listed, tmp_path):
        """An exact copy under another name is not the file that was reviewed."""
        for name in ("a.txt", "copy.txt"):
            (tmp_path / name).write_text(self.TEXT)
        listed("a.txt", ("line 2", 1))
        code, out = check(tmp_path)
        assert code == 1 and "FAIL: 1 unmasked" in out
        assert "copy.txt line 2" in out.split("FAIL")[1] and "  a.txt" not in out.split("FAIL")[1]

    def test_a_hit_on_a_page_is_matched_by_its_position(self, check, listed, tmp_path):
        (tmp_path / "scan.pdf").write_bytes(as_pdf(card(NUMBER)))
        _, out = check(tmp_path / "scan.pdf")
        places = [line.split("scan.pdf ")[1].rsplit(": ", 1)[0] for line in out.splitlines()
                  if "as shown" in line]
        assert places and all("% across and" in place for place in places)

        listed("scan.pdf", *Counter(places).items())
        assert check(tmp_path / "scan.pdf")[0] == 0
        listed("scan.pdf", ("page 1, as shown, 1% across and 1% down", len(places)))
        assert check(tmp_path / "scan.pdf")[0] == 1

    @pytest.mark.parametrize("change", [{"reason": " "}, {"hits": 5}, {"hits": 0, "found": []}])
    def test_an_incomplete_entry_stops_the_check(self, check, listed, tmp_path, change):
        (tmp_path / "a.txt").write_text(self.TEXT)
        listed("a.txt", ("line 2", 1), **change)
        with pytest.raises(ValueError, match="privacy_false_alarms"):
            check(tmp_path)

    def test_the_committed_list_is_complete_and_masked(self, check, repo_root):
        import check_privacy

        entries = check_privacy.load_reviewed()
        assert {name: entry["hits"] for name, entry in entries.items()} == {
            "data/public_docs/local/ocr/pnb-housing-home-loan-mitc-te/p8.txt": 1,
            "data/public_docs/local/pdf/au-bank-gold-loan-charges.pdf": 3,
        }
        for entry in entries.values():
            assert len(entry["sha256"]) == 64 and entry["reviewed_by"] and entry["reviewed_on"]
            assert all(hit["shown"].startswith("XXXX XXXX ") for hit in entry["found"])
        assert check(repo_root / check_privacy.REVIEWED)[0] == 0


class TestInstalledWebsiteTools:
    """Only ``website/node_modules`` is skipped. A number anywhere near it still fails."""

    @pytest.fixture
    def project(self, check, tmp_path, monkeypatch):
        """Make ``tmp_path`` the project, with a number in the skipped folder."""
        import check_privacy

        monkeypatch.setattr(check_privacy, "REPO_ROOT", tmp_path)

        def add(name: str) -> None:
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"ref {NUMBER}\n")

        add("website/node_modules/tool/notes.txt")
        return add

    def test_the_folder_is_skipped_and_named(self, check, project, tmp_path):
        code, out = check(tmp_path)
        assert code == 0 and "FAIL" not in out
        assert "SKIPPED: website/node_modules (1 files of installed third-party tools" in out

    @pytest.mark.parametrize("name", [
        "website/src/pages/Home.tsx", "website/src/styles.css", "website/worker/api.ts",
        "website/scripts/build.mjs", "website/content/documents.json", "website/wrangler.jsonc",
        "website/dist/index.html", "website/dist/_headers", "website/dist/icon.svg",
        "website/dist/assets/client-abcdefgh.js", "website/dist/assets/client-abcdefgh.css",
        # Other folders with that name, or nearly that name.
        "node_modules/a.txt", "tools/node_modules/a.txt", "website/src/node_modules/a.txt",
        "website/dist/node_modules/a.txt", "data/website/node_modules/a.txt",
        "website/node_modules_old/a.txt",
    ])
    def test_a_number_anywhere_else_still_fails(self, check, project, tmp_path, name):
        project(name)
        code, out = check(tmp_path)
        assert code == 1 and "FAIL: 1 unmasked" in out and f"  {name} " in out
        assert "SKIPPED: website/node_modules" in out

    def test_the_folder_is_checked_when_asked_for_by_name(self, check, project, tmp_path):
        code, out = check(tmp_path / "website/node_modules")
        assert code == 1 and "SKIPPED" not in out

    def test_nothing_is_called_skipped_when_it_was_not_in_the_way(self, check, project, tmp_path):
        (tmp_path / "docs").mkdir()
        code, out = check(tmp_path / "docs")
        assert code == 0 and "SKIPPED" not in out


class TestDemoPack:
    def test_the_committed_card_images_are_masked(self, repo_root):
        if not (repo_root / "data/demo/pages").exists():
            pytest.skip("the demo page images are not in this repository")
        pages = sorted((repo_root / "data/demo/pages").glob("kyc_aadhaar_*/page_*.jpg"))
        assert len(pages) == 8
        for path in pages:
            assert find_numbers(Image.open(path)) == [], path

    def test_unmasked_and_uploaded_pages_are_never_published(
        self, repo_root, isolated_data, tmp_path, monkeypatch
    ):
        monkeypatch.syspath_prepend(str(repo_root / "scripts"))
        import build_demo_pack

        def page(doc_id, image):
            folder = isolated_data / "pages" / doc_id
            folder.mkdir(parents=True)
            image.save(folder / "page_001.jpg")

        target = tmp_path / "demo" / "pages"
        (tmp_path / "demo" / "extractions").mkdir(parents=True)
        (tmp_path / "demo" / "extractions" / "kyc_pan_001.json").write_text("{}")
        page("kyc_pan_001", picture(draw(FORM)))
        page("somebody_s_upload", picture(draw(FORM)))
        assert build_demo_pack.copy_page_images(target)[0] == 1
        assert [p.name for p in target.iterdir()] == ["kyc_pan_001"]

        card(NUMBER).save(isolated_data / "pages" / "kyc_pan_001" / "page_001.jpg")
        with pytest.raises(RuntimeError, match="shows a full Aadhaar number"):
            build_demo_pack.copy_page_images(target)
