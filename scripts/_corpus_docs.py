"""reportlab builders for the synthetic BFSI corpus.

Each builder returns ``(pdf_bytes, ground_truth)``. Ground-truth values are recorded
**exactly as printed**, so the evaluator compares like with like; kind-aware comparison
(dates, amounts) happens at evaluation time rather than by normalising here.

**Every page is marked SYNTHETIC**, in a line at the top and bottom and in large pale letters
across the middle. ``_finish`` does it, and every builder ends there, so no page can leave
without the mark. A scan is a picture of a marked page, so it carries the mark too.

Defects are injected one per document at most, so that a defect-detection rate stays
interpretable. The defect taxonomy is in ``DEFECTS``.
"""

from __future__ import annotations

import io
import random
from datetime import date, timedelta
from functools import lru_cache
from typing import Any, Callable

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

from _corpus_people import (
    CLAIM_TYPES, GARAGES, HOSPITALS, INSURERS, LOAN_PURPOSES, UTILITIES,
    Person, indian_group, make_aadhaar, make_ifsc, make_pan,
)

W, H = A4
MARGIN = 20 * 2.834  # 20mm in points

# Reference "today" for every relative date in the corpus. Set by the generator from
# ``corpus.as_of_date`` so the corpus is reproducible rather than drifting with the
# calendar. See that config key for why.
_AS_OF: date | None = None


def set_as_of(value: date) -> None:
    """Pin the reference date used for every generated document date."""
    global _AS_OF
    _AS_OF = value


def _today() -> date:
    if _AS_OF is None:
        raise RuntimeError(
            "the corpus reference date was not set; call set_as_of() before building "
            "documents, or dates will drift between runs"
        )
    return _AS_OF

DEFECTS = (
    "missing_required_field",
    "name_mismatch",
    "expired_document",
    "emi_mismatch",
    "invalid_pan",
    "invalid_ifsc",
    "invalid_aadhaar_checksum",
    "future_dated",
)

# Which defects each document type can carry.
APPLICABLE_DEFECTS: dict[str, tuple[str, ...]] = {
    "kyc_pan": ("missing_required_field", "name_mismatch", "invalid_pan"),
    "kyc_aadhaar": ("missing_required_field", "name_mismatch", "invalid_aadhaar_checksum"),
    "kyc_passport": ("missing_required_field", "name_mismatch", "expired_document"),
    "kyc_address_proof": ("missing_required_field", "name_mismatch", "expired_document"),
    "loan_agreement": (
        "missing_required_field", "name_mismatch", "emi_mismatch",
        "invalid_ifsc", "future_dated",
    ),
    "insurance_claim": (
        "missing_required_field", "name_mismatch", "invalid_ifsc", "future_dated",
    ),
}


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------

def _text(c: canvas.Canvas, x: float, y: float, s: str, size: int = 10,
          bold: bool = False) -> None:
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    c.drawString(x, y, s)


def _centre(c: canvas.Canvas, y: float, s: str, size: int = 12, bold: bool = True) -> None:
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    c.drawCentredString(W / 2, y, s)


def _kv(c: canvas.Canvas, x: float, y: float, label: str, value: str | None,
        label_w: float = 150, size: int = 10) -> None:
    """Draw a ``Label : value`` row. A None value draws the label and leaves it blank."""
    _text(c, x, y, label, size)
    _text(c, x + label_w, y, ":", size)
    if value is not None:
        _text(c, x + label_w + 10, y, str(value), size, bold=True)


def _para(c: canvas.Canvas, x: float, y: float, body: str, width: float,
          size: int = 9, leading: float = 12) -> float:
    """Draw a wrapped paragraph. Returns the y coordinate below the last line."""
    c.setFont("Helvetica", size)
    for line in simpleSplit(body, "Helvetica", size, width):
        c.drawString(x, y, line)
        y -= leading
    return y


def _rule(c: canvas.Canvas, y: float, x0: float = MARGIN, x1: float = W - MARGIN) -> None:
    c.setLineWidth(0.6)
    c.line(x0, y, x1, y)


def _box(c: canvas.Canvas, x: float, y: float, w: float, h: float) -> None:
    c.setLineWidth(0.8)
    c.rect(x, y, w, h)


def _new_canvas() -> tuple[canvas.Canvas, io.BytesIO]:
    buf = io.BytesIO()
    # invariant=True suppresses the creation timestamp and document ID reportlab would
    # otherwise embed, which made two runs of the generator produce byte-different PDFs
    # from identical content. With it, the corpus is reproducible at the byte level and
    # not merely at the content level.
    c = canvas.Canvas(buf, pagesize=A4, invariant=True)
    c.setTitle("")        # no metadata leakage of synthetic identities
    c.setAuthor("")
    return c, buf


SYNTHETIC_LINE = "SYNTHETIC - a made-up sample, not a real document"


@lru_cache(maxsize=1)
def _pale_mark() -> bytes:
    """The line at the top, and the word SYNTHETIC in large pale letters, as one picture.

    A picture and not text, because the first line of a page's text means something: on an
    electricity bill it is the supplier.
    """
    from PIL import Image, ImageDraw, ImageFont

    scale = 3
    page = Image.new("RGB", (round(W) * scale, round(H) * scale), "white")
    font = ImageFont.load_default(size=88 * scale)
    word = Image.new("L", (700 * scale, 130 * scale), 0)
    ImageDraw.Draw(word).text((350 * scale, 65 * scale), "SYNTHETIC", fill=255, font=font,
                              anchor="mm")
    word = word.rotate(35, expand=True, resample=Image.BICUBIC)
    pale = Image.new("RGB", word.size, (226, 226, 226))
    for part in (0.30, 0.72):
        page.paste(pale, ((page.width - word.width) // 2,
                          round(page.height * part) - word.height // 2), word)
    ImageDraw.Draw(page).text((page.width // 2, 22 * scale), SYNTHETIC_LINE, fill="black",
                              font=ImageFont.load_default(size=10 * scale), anchor="mm")
    out = io.BytesIO()
    page.save(out, format="PNG", optimize=True)
    return out.getvalue()


def mark_synthetic(pdf_bytes: bytes) -> bytes:
    """Mark every page SYNTHETIC: a line at the top and bottom, and pale letters behind.

    The bottom line is real text, so the mark is also there for programs that read only text.
    """
    import pymupdf

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        for page in pdf:
            page.insert_image(page.rect, stream=_pale_mark(), overlay=False)
            width = pymupdf.get_text_length(SYNTHETIC_LINE, fontname="hebo", fontsize=9)
            page.insert_text(((page.rect.width - width) / 2, page.rect.height - 18),
                             SYNTHETIC_LINE, fontname="hebo", fontsize=9)
        pdf.set_metadata({})          # no timestamp, so two runs give the same bytes
        return pdf.tobytes(garbage=3, deflate=True, no_new_id=True)


def _finish(c: canvas.Canvas, buf: io.BytesIO) -> bytes:
    c.save()
    return mark_synthetic(buf.getvalue())


def _fmt_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


# ---------------------------------------------------------------------------
# KYC: PAN card
# ---------------------------------------------------------------------------

def build_pan(p: Person, rng: random.Random, defect: str | None) -> tuple[bytes, dict]:
    c, buf = _new_canvas()
    gt: dict[str, Any] = {}

    pan = p.pan
    name = p.full_name
    father = p.father_name

    if defect == "invalid_pan":
        # Break the holder-type character, which the validator checks explicitly.
        pan = pan[:3] + "X" + pan[4:]
    elif defect == "name_mismatch":
        name = _mismatched_name(p, rng)
    elif defect == "missing_required_field":
        father = None   # optional in the schema, so drop DOB instead below

    top = H - MARGIN
    _centre(c, top - 10, "INCOME TAX DEPARTMENT", 13)
    _centre(c, top - 26, "GOVT. OF INDIA", 11)
    _rule(c, top - 36)

    card_h = 150
    card_y = top - 70 - card_h
    _box(c, MARGIN, card_y, W - 2 * MARGIN, card_h)

    _text(c, MARGIN + 14, card_y + card_h - 24, "Permanent Account Number Card", 9)
    _text(c, MARGIN + 14, card_y + card_h - 52, pan, 16, bold=True)

    y = card_y + card_h - 84
    _kv(c, MARGIN + 14, y, "Name", name, label_w=110)
    y -= 20
    _kv(c, MARGIN + 14, y, "Father's Name", father, label_w=110)
    y -= 20

    dob_printed: str | None = p.dob
    if defect == "missing_required_field":
        dob_printed = None          # date_of_birth is a required field: a real gap
    _kv(c, MARGIN + 14, y, "Date of Birth", dob_printed, label_w=110)

    _text(c, W - MARGIN - 150, card_y + 18, "Signature", 8)
    c.line(W - MARGIN - 150, card_y + 30, W - MARGIN - 30, card_y + 30)

    y = card_y - 40
    _para(
        c, MARGIN, y,
        "This card is issued under the provisions of the Income-tax Act, 1961. "
        "It is accepted as an Officially Valid Document for the purposes of customer "
        "identification under the Reserve Bank of India Know Your Customer directions.",
        W - 2 * MARGIN,
    )

    gt = {
        "full_name": name,
        "father_name": father,
        "date_of_birth": dob_printed,
        "pan_number": pan,
    }
    return _finish(c, buf), gt


# ---------------------------------------------------------------------------
# KYC: Aadhaar
# ---------------------------------------------------------------------------

def build_aadhaar(p: Person, rng: random.Random, defect: str | None) -> tuple[bytes, dict]:
    c, buf = _new_canvas()

    aadhaar = p.aadhaar
    checksum_valid = True
    name = p.full_name
    address: str | None = p.full_address

    if defect == "invalid_aadhaar_checksum":
        aadhaar = make_aadhaar(rng, valid_checksum=False)
        checksum_valid = False
    elif defect == "name_mismatch":
        name = _mismatched_name(p, rng)
    elif defect == "missing_required_field":
        address = None

    grouped = f"{aadhaar[0:4]} {aadhaar[4:8]} {aadhaar[8:12]}"

    top = H - MARGIN
    _centre(c, top - 10, "Government of India", 13)
    _centre(c, top - 27, "Unique Identification Authority of India", 10)
    _rule(c, top - 37)

    card_h = 190
    card_y = top - 60 - card_h
    _box(c, MARGIN, card_y, W - 2 * MARGIN, card_h)

    _box(c, MARGIN + 14, card_y + card_h - 110, 76, 92)   # photo placeholder
    _text(c, MARGIN + 26, card_y + card_h - 68, "PHOTO", 8)

    x = MARGIN + 110
    y = card_y + card_h - 30
    _kv(c, x, y, "Name", name, label_w=100)
    y -= 20
    _kv(c, x, y, "Date of Birth", p.dob, label_w=100)
    y -= 20
    _kv(c, x, y, "Gender", p.gender, label_w=100)
    y -= 30
    _text(c, x, y, grouped, 15, bold=True)
    y -= 22
    _text(c, x, y, "Aadhaar - Aam Aadmi ka Adhikar", 8)

    y = card_y - 30
    _text(c, MARGIN, y, "Address", 10, bold=True)
    y -= 16
    if address:
        y = _para(c, MARGIN, y, address, W - 2 * MARGIN - 120)
    else:
        _text(c, MARGIN, y, "(not available)", 9)
        y -= 14

    y -= 16
    _para(
        c, MARGIN, y,
        "Aadhaar is proof of identity, not of citizenship. "
        "Verify the identity of the holder before relying on this document.",
        W - 2 * MARGIN,
    )

    # Ground truth stores the MASKED form: a full Aadhaar is never persisted anywhere,
    # including in the labels. The evaluator therefore scores the last 4 digits.
    gt = {
        "full_name": name,
        "date_of_birth": p.dob,
        "gender": p.gender,
        "aadhaar_number": f"XXXX XXXX {aadhaar[-4:]}",
        "address": address,
    }
    return _finish(c, buf), gt, checksum_valid  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# KYC: Passport
# ---------------------------------------------------------------------------

def build_passport(p: Person, rng: random.Random, defect: str | None) -> tuple[bytes, dict]:
    c, buf = _new_canvas()

    name = p.full_name
    issue = _today() - timedelta(days=rng.randint(400, 2600))
    expiry = issue + timedelta(days=365 * 10)
    place: str | None = p.city

    if defect == "expired_document":
        issue = _today() - timedelta(days=rng.randint(4100, 4600))
        expiry = issue + timedelta(days=365 * 10)       # already in the past
    elif defect == "name_mismatch":
        name = _mismatched_name(p, rng)
    elif defect == "missing_required_field":
        place = None

    parts = name.split()
    surname = parts[-1]
    given = " ".join(parts[:-1]) or parts[0]

    top = H - MARGIN
    _centre(c, top - 10, "REPUBLIC OF INDIA", 14)
    _centre(c, top - 28, "PASSPORT", 11)
    _rule(c, top - 38)

    y = top - 64
    _kv(c, MARGIN, y, "Type", "P", label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Country Code", "IND", label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Passport No.", p.passport, label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Surname", surname.upper(), label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Given Name(s)", given.upper(), label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Nationality", "INDIAN", label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Sex", "M" if p.gender == "Male" else "F", label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Date of Birth", p.dob, label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Place of Birth", p.city, label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Place of Issue", place, label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Date of Issue", _fmt_date(issue), label_w=170)
    y -= 19
    _kv(c, MARGIN, y, "Date of Expiry", _fmt_date(expiry), label_w=170)

    y -= 40
    _rule(c, y)
    y -= 18
    _para(
        c, MARGIN, y,
        "Holder's signature and address are recorded on the reverse. "
        "This passport is an Officially Valid Document for customer identification "
        "under the Reserve Bank of India Know Your Customer directions.",
        W - 2 * MARGIN,
    )

    gt = {
        "full_name": name,
        "passport_number": p.passport,
        "date_of_birth": p.dob,
        "date_of_issue": _fmt_date(issue),
        "date_of_expiry": _fmt_date(expiry),
        "place_of_issue": place,
    }
    return _finish(c, buf), gt


# ---------------------------------------------------------------------------
# KYC: Address proof (electricity bill)
# ---------------------------------------------------------------------------

def build_address_proof(
    p: Person, rng: random.Random, defect: str | None
) -> tuple[bytes, dict]:
    c, buf = _new_canvas()

    provider = rng.choice(UTILITIES)
    name = p.full_name
    # 5 to 70 days deliberately straddles the 62-day acceptance window for proof of
    # address, so the corpus contains naturally borderline-stale bills as well as the
    # deliberately expired ones. A real intake queue sees both, and a corpus where every
    # unlabelled document passes every rule would make the validators look better than
    # they are.
    bill_date = _today() - timedelta(days=rng.randint(5, 70))
    consumer: str | None = f"{rng.randint(100000000, 999999999)}"
    address: str | None = p.full_address

    if defect == "expired_document":
        # RBI treats a utility bill older than two months as stale for address proof.
        bill_date = _today() - timedelta(days=rng.randint(200, 500))
    elif defect == "name_mismatch":
        name = _mismatched_name(p, rng)
    elif defect == "missing_required_field":
        address = None

    units = rng.randint(60, 540)
    amount = round(units * rng.uniform(6.2, 9.4), 2)
    period_end = bill_date - timedelta(days=2)
    period_start = period_end - timedelta(days=30)

    top = H - MARGIN
    _centre(c, top - 10, provider, 12)
    _centre(c, top - 26, "ELECTRICITY BILL / STATEMENT OF ACCOUNT", 9)
    _rule(c, top - 36)

    y = top - 60
    _kv(c, MARGIN, y, "Consumer Number", consumer, label_w=160)
    y -= 19
    _kv(c, MARGIN, y, "Consumer Name", name, label_w=160)
    y -= 19
    _kv(c, MARGIN, y, "Bill Date", _fmt_date(bill_date), label_w=160)
    y -= 19
    _kv(c, MARGIN, y, "Billing Period",
        f"{_fmt_date(period_start)} to {_fmt_date(period_end)}", label_w=160)
    y -= 19
    _kv(c, MARGIN, y, "Units Consumed", f"{units} kWh", label_w=160)
    y -= 19
    _kv(c, MARGIN, y, "Amount Payable", f"Rs. {indian_group(amount)}", label_w=160)

    y -= 34
    _text(c, MARGIN, y, "Service Address", 10, bold=True)
    y -= 16
    if address:
        y = _para(c, MARGIN, y, address, W - 2 * MARGIN - 140)
    else:
        _text(c, MARGIN, y, "(address not printed)", 9)
        y -= 14

    y -= 24
    _rule(c, y)
    y -= 18
    _para(
        c, MARGIN, y,
        "A utility bill not older than two months is accepted as proof of address "
        "under the Reserve Bank of India Know Your Customer directions. "
        "Please quote the consumer number in all correspondence.",
        W - 2 * MARGIN,
    )

    gt = {
        "full_name": name,
        "address": address,
        "bill_date": _fmt_date(bill_date),
        "service_provider": provider,
        "consumer_number": consumer,
    }
    return _finish(c, buf), gt


def _mismatched_name(p: Person, rng: random.Random) -> str:
    """Return a name that will not match the customer's canonical name.

    This is the realistic BFSI failure: a different person's name on one document in a
    file, not a typo. Extraction should still read it correctly; the cross-document
    validator is what must flag it.
    """
    from faker import Faker

    fake = Faker("en_IN")
    other = fake.name_male() if p.gender == "Male" else fake.name_female()
    for prefix in ("Dr. ", "Mr. ", "Mrs. ", "Ms. ", "Miss "):
        other = other.replace(prefix, "")
    return other


# ---------------------------------------------------------------------------
# Loan agreement (two pages, so source-page attribution is genuinely tested)
# ---------------------------------------------------------------------------

def build_loan(p: Person, rng: random.Random, defect: str | None) -> tuple[bytes, dict]:
    c, buf = _new_canvas()

    borrower = p.full_name
    purpose = rng.choice(LOAN_PURPOSES)
    principal = float(rng.choice([250000, 400000, 500000, 750000, 1200000, 1800000, 2500000]))
    rate = round(rng.uniform(8.15, 14.75), 2)
    tenure = rng.choice([24, 36, 48, 60, 84, 120, 180, 240])
    ifsc = p.ifsc
    sanction = _today() - timedelta(days=rng.randint(10, 700))
    co_applicant: str | None = None
    if rng.random() < 0.45:
        from faker import Faker

        co_applicant = Faker("en_IN").name().replace("Dr. ", "").replace("Mr. ", "")
        co_applicant = co_applicant.replace("Mrs. ", "").replace("Ms. ", "")

    from clauseiq.validate.rules import emi_for

    emi = emi_for(principal, rate, tenure)

    if defect == "emi_mismatch":
        # Shift the instalment well outside the 2% reconciliation tolerance.
        emi *= rng.choice([0.62, 0.74, 1.28, 1.45])
    elif defect == "invalid_ifsc":
        ifsc = make_ifsc(p.bank_code, rng, valid=False)
    elif defect == "name_mismatch":
        borrower = _mismatched_name(p, rng)
    elif defect == "future_dated":
        sanction = _today() + timedelta(days=rng.randint(30, 240))

    emi_printed = f"Rs. {indian_group(emi)}"
    tenure_printed = f"{tenure} months"
    principal_printed = f"Rs. {indian_group(principal)}"
    rate_printed = f"{rate}% per annum"
    account = p.account_number

    missing_field: str | None = None
    if defect == "missing_required_field":
        missing_field = rng.choice(
            ["emi_amount", "annual_interest_rate", "tenure_months", "sanction_date"]
        )

    # ---------------- page 1 ----------------
    top = H - MARGIN
    _centre(c, top - 10, p.bank_name.upper(), 13)
    _centre(c, top - 28, f"{purpose.upper()} AGREEMENT", 11)
    _rule(c, top - 38)

    y = top - 62
    _text(c, MARGIN, y, "1. PARTIES TO THE AGREEMENT", 10, bold=True)
    y -= 18
    y = _para(
        c, MARGIN, y,
        f"This agreement is made between {p.bank_name} (hereinafter 'the Lender') and "
        f"the borrower named below (hereinafter 'the Borrower'). By signing this "
        f"agreement the Borrower accepts the particulars and the terms set out herein.",
        W - 2 * MARGIN,
    )

    y -= 14
    _kv(c, MARGIN, y, "Borrower Name", borrower, label_w=180)
    y -= 19
    _kv(c, MARGIN, y, "Co-Applicant Name", co_applicant if co_applicant else "Not applicable",
        label_w=180)
    y -= 19
    _kv(c, MARGIN, y, "Customer ID", p.customer_id, label_w=180)
    y -= 19
    _kv(c, MARGIN, y, "Permanent Account Number", p.pan, label_w=180)

    y -= 34
    _text(c, MARGIN, y, "2. LOAN PARTICULARS", 10, bold=True)
    y -= 20

    rows: list[tuple[str, str | None]] = [
        ("Loan Account Number", account),
        ("Purpose of Loan", purpose),
        ("Sanctioned Principal", None if missing_field == "sanction_date" else principal_printed),
        ("Rate of Interest", None if missing_field == "annual_interest_rate" else rate_printed),
        ("Tenure", None if missing_field == "tenure_months" else tenure_printed),
        ("Equated Monthly Instalment", None if missing_field == "emi_amount" else emi_printed),
        ("Date of Sanction", None if missing_field == "sanction_date" else _fmt_date(sanction)),
    ]
    # "Sanctioned Principal" must not be blanked by the sanction_date case above.
    rows[2] = ("Sanctioned Principal", principal_printed)

    box_top = y + 8
    for label, value in rows:
        _kv(c, MARGIN + 10, y, label, value, label_w=200)
        y -= 20
    _box(c, MARGIN, y + 12, W - 2 * MARGIN, box_top - y - 4)

    y -= 22
    _text(c, MARGIN, y, "3. DISBURSEMENT ACCOUNT", 10, bold=True)
    y -= 20
    _kv(c, MARGIN + 10, y, "Bank Name", p.bank_name, label_w=200)
    y -= 19
    _kv(c, MARGIN + 10, y, "IFSC Code", ifsc, label_w=200)
    y -= 19
    _kv(c, MARGIN + 10, y, "Branch", f"{p.city} Branch", label_w=200)

    c.showPage()

    # ---------------- page 2 ----------------
    y = H - MARGIN - 10
    _centre(c, y, "TERMS, CONDITIONS AND DECLARATIONS", 11)
    y -= 12
    _rule(c, y)
    y -= 26

    clauses = [
        ("4. REPAYMENT",
         "The Borrower shall repay the loan in equated monthly instalments as stated in "
         "clause 2. Instalments are payable on or before the fifth day of each calendar "
         "month. The Lender may revise the instalment where the rate of interest is "
         "linked to an external benchmark and that benchmark moves."),
        ("5. PREPAYMENT",
         "The Borrower may prepay the whole or part of the outstanding principal. Charges "
         "for prepayment, where applicable, are set out in the schedule of charges "
         "published by the Lender and are governed by the Reserve Bank of India Fair "
         "Practices Code for lenders."),
        ("6. DEFAULT",
         "Failure to pay any instalment on its due date constitutes an event of default. "
         "On default the Lender may recall the entire outstanding amount and may report "
         "the default to credit information companies as required by law."),
        ("7. KEY FACTS AND GRIEVANCE REDRESSAL",
         "A Key Facts Statement setting out the all-inclusive cost of the loan has been "
         "furnished to the Borrower separately. Any grievance may be raised with the "
         "branch and, if unresolved within thirty days, escalated to the Banking "
         "Ombudsman under the Reserve Bank of India scheme."),
        ("8. DECLARATION BY THE BORROWER",
         "The Borrower declares that the information furnished for the purposes of "
         "customer identification is true and complete, that the documents submitted are "
         "genuine, and that the Borrower consents to the processing of personal data for "
         "the stated purpose in accordance with applicable data protection law."),
    ]
    for heading, body in clauses:
        _text(c, MARGIN, y, heading, 10, bold=True)
        y -= 16
        y = _para(c, MARGIN, y, body, W - 2 * MARGIN)
        y -= 12

    y -= 24
    _text(c, MARGIN, y, "Signature of Borrower", 9)
    c.line(MARGIN, y - 6, MARGIN + 170, y - 6)
    _text(c, W / 2 + 30, y, "For " + p.bank_name, 9)
    c.line(W / 2 + 30, y - 6, W - MARGIN, y - 6)
    y -= 26
    _text(c, MARGIN, y, f"Date: {_fmt_date(sanction)}", 9)
    _text(c, W / 2 + 30, y, "Authorised Signatory", 9)

    gt = {
        "borrower_name": borrower,
        "co_applicant_name": co_applicant,
        "loan_account_number": account,
        "principal_amount": principal_printed,
        "annual_interest_rate": None if missing_field == "annual_interest_rate" else rate_printed,
        "tenure_months": None if missing_field == "tenure_months" else tenure_printed,
        "emi_amount": None if missing_field == "emi_amount" else emi_printed,
        "sanction_date": None if missing_field == "sanction_date" else _fmt_date(sanction),
        "bank_name": p.bank_name,
        "ifsc_code": ifsc,
    }
    return _finish(c, buf), gt


# ---------------------------------------------------------------------------
# Insurance claim form
# ---------------------------------------------------------------------------

def build_claim(p: Person, rng: random.Random, defect: str | None) -> tuple[bytes, dict]:
    c, buf = _new_canvas()

    insurer = rng.choice(INSURERS)
    claim_type = rng.choice(CLAIM_TYPES)
    insured = p.full_name
    ifsc = p.ifsc
    sum_insured = float(rng.choice([200000, 300000, 500000, 750000, 1000000]))
    claim_amount = round(sum_insured * rng.uniform(0.08, 0.72), -2)
    incident = _today() - timedelta(days=rng.randint(12, 160))
    claim_date = incident + timedelta(days=rng.randint(2, 24))
    provider = rng.choice(HOSPITALS if "Health" in claim_type else GARAGES)
    nominee: str | None = None
    if rng.random() < 0.6:
        from faker import Faker

        nominee = Faker("en_IN").name().replace("Dr. ", "").replace("Mr. ", "")
        nominee = nominee.replace("Mrs. ", "").replace("Ms. ", "")

    if defect == "invalid_ifsc":
        ifsc = make_ifsc(p.bank_code, rng, valid=False)
    elif defect == "name_mismatch":
        insured = _mismatched_name(p, rng)
    elif defect == "future_dated":
        # A claim dated before the incident it describes: a classic data-integrity defect.
        claim_date = incident - timedelta(days=rng.randint(5, 40))

    missing_field: str | None = None
    if defect == "missing_required_field":
        missing_field = rng.choice(["claim_amount", "incident_date", "policy_number"])

    policy = f"POL/{rng.randint(10, 99)}/{rng.randint(1000000, 9999999)}"
    claim_no = f"CLM{_today().year}{rng.randint(100000, 999999)}"

    top = H - MARGIN
    _centre(c, top - 10, insurer.upper(), 12)
    _centre(c, top - 27, "CLAIM INTIMATION AND SETTLEMENT FORM", 10)
    _rule(c, top - 37)

    y = top - 60
    _text(c, MARGIN, y, "PART A - POLICY AND CLAIM DETAILS", 10, bold=True)
    y -= 20
    _kv(c, MARGIN + 10, y, "Claim Number", claim_no, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Policy Number",
        None if missing_field == "policy_number" else policy, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Type of Claim", claim_type, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Sum Insured", f"Rs. {indian_group(sum_insured)}", label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Amount Claimed",
        None if missing_field == "claim_amount" else f"Rs. {indian_group(claim_amount)}",
        label_w=190)

    y -= 32
    _text(c, MARGIN, y, "PART B - INSURED PERSON", 10, bold=True)
    y -= 20
    _kv(c, MARGIN + 10, y, "Name of Insured", insured, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Date of Birth", p.dob, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Contact Number", p.phone, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Nominee", nominee if nominee else "Not declared", label_w=190)

    y -= 32
    _text(c, MARGIN, y, "PART C - INCIDENT", 10, bold=True)
    y -= 20
    _kv(c, MARGIN + 10, y, "Date of Incident",
        None if missing_field == "incident_date" else _fmt_date(incident), label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Date of Claim Intimation", _fmt_date(claim_date), label_w=190)
    y -= 19
    label = "Treating Hospital" if "Health" in claim_type else "Repairing Garage"
    _kv(c, MARGIN + 10, y, label, provider, label_w=190)

    y -= 32
    _text(c, MARGIN, y, "PART D - PAYOUT ACCOUNT", 10, bold=True)
    y -= 20
    _kv(c, MARGIN + 10, y, "Bank Name", p.bank_name, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "IFSC Code", ifsc, label_w=190)
    y -= 19
    _kv(c, MARGIN + 10, y, "Account Number", p.account_number, label_w=190)

    y -= 34
    _rule(c, y)
    y -= 18
    y = _para(
        c, MARGIN, y,
        "I declare that the information given above is true to the best of my knowledge "
        "and belief, and that I have not concealed any material fact. I understand that "
        "the claim is subject to the terms of the policy and to the claim settlement "
        "timelines prescribed by the Insurance Regulatory and Development Authority of "
        "India. I consent to the processing of my personal data for the purpose of "
        "assessing and settling this claim.",
        W - 2 * MARGIN,
    )
    y -= 26
    _text(c, MARGIN, y, "Signature of Claimant", 9)
    c.line(MARGIN, y - 6, MARGIN + 170, y - 6)
    _text(c, W / 2 + 30, y, f"Date: {_fmt_date(claim_date)}", 9)

    gt = {
        "insured_name": insured,
        "policy_number": None if missing_field == "policy_number" else policy,
        "claim_number": claim_no,
        "claim_amount": None if missing_field == "claim_amount"
                        else f"Rs. {indian_group(claim_amount)}",
        "sum_insured": f"Rs. {indian_group(sum_insured)}",
        "incident_date": None if missing_field == "incident_date" else _fmt_date(incident),
        "claim_date": _fmt_date(claim_date),
        "nominee_name": nominee,
        "hospital_or_garage": provider,
        "ifsc_code": ifsc,
    }
    return _finish(c, buf), gt


# ---------------------------------------------------------------------------
# Uniform builder interface
# ---------------------------------------------------------------------------

def build(doc_type: str, p: Person, rng: random.Random,
          defect: str | None) -> tuple[bytes, dict, dict]:
    """Build one document. Returns ``(pdf_bytes, ground_truth_fields, extra_signals)``.

    ``extra_signals`` carries document-level facts that are not extractable fields, such
    as whether the printed Aadhaar satisfies its checksum.
    """
    if doc_type == "kyc_pan":
        pdf, gt = build_pan(p, rng, defect)
        return pdf, gt, {}
    if doc_type == "kyc_aadhaar":
        pdf, gt, checksum_valid = build_aadhaar(p, rng, defect)  # type: ignore[misc]
        return pdf, gt, {"aadhaar_checksum_valid": checksum_valid}
    if doc_type == "kyc_passport":
        pdf, gt = build_passport(p, rng, defect)
        return pdf, gt, {}
    if doc_type == "kyc_address_proof":
        pdf, gt = build_address_proof(p, rng, defect)
        return pdf, gt, {}
    if doc_type == "loan_agreement":
        pdf, gt = build_loan(p, rng, defect)
        return pdf, gt, {}
    if doc_type == "insurance_claim":
        pdf, gt = build_claim(p, rng, defect)
        return pdf, gt, {}
    raise KeyError(f"no builder for doc_type {doc_type!r}")
