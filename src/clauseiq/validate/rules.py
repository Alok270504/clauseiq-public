"""Deterministic rule validators.

These are the most trustworthy signal in the pipeline: a PAN either matches the
Income Tax Department's format or it does not, and no amount of model confidence
changes that. A failure therefore forces human review directly, whatever the blended
confidence score.

Each validator returns ``not_applicable`` rather than ``pass`` when it has nothing to
say (an absent optional field, a field no rule covers). Conflating "no evidence" with
"verified correct" would inflate every confidence score in the system.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from clauseiq import verhoeff

ValidationStatusT = Literal["pass", "fail", "not_applicable"]


@dataclass(frozen=True)
class ValidationResult:
    status: ValidationStatusT
    message: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "pass"


PASS = ValidationResult("pass")


def _na(msg: str) -> ValidationResult:
    return ValidationResult("not_applicable", msg)


def _fail(msg: str) -> ValidationResult:
    return ValidationResult("fail", msg)


# ---------------------------------------------------------------------------
# PAN
# ---------------------------------------------------------------------------

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")

# 4th character encodes the holder category.
PAN_HOLDER_TYPES = {
    "P": "Individual", "C": "Company", "H": "Hindu Undivided Family",
    "F": "Firm", "A": "Association of Persons", "T": "Trust",
    "B": "Body of Individuals", "L": "Local Authority",
    "J": "Artificial Juridical Person", "G": "Government",
}


def is_valid_pan(value: str | None) -> bool:
    return bool(value) and bool(PAN_RE.match(str(value).strip().upper()))


def validate_pan(value: str | None) -> ValidationResult:
    if not value:
        return _fail("PAN is absent")
    v = str(value).strip().upper()
    if not PAN_RE.match(v):
        return _fail(f"PAN {v!r} does not match AAAAA9999A")
    holder = v[3]
    if holder not in PAN_HOLDER_TYPES:
        return _fail(f"PAN 4th character {holder!r} is not a known holder type")
    return ValidationResult("pass", f"valid PAN, holder type {PAN_HOLDER_TYPES[holder]}")


# ---------------------------------------------------------------------------
# IFSC
# ---------------------------------------------------------------------------

IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def is_valid_ifsc(value: str | None) -> bool:
    return bool(value) and bool(IFSC_RE.match(str(value).strip().upper()))


def validate_ifsc(value: str | None) -> ValidationResult:
    if not value:
        return _na("IFSC absent")
    v = str(value).strip().upper()
    if not IFSC_RE.match(v):
        return _fail(f"IFSC {v!r} does not match AAAA0XXXXXX (5th char must be 0)")
    return ValidationResult("pass", f"valid IFSC, bank code {v[:4]}")


# ---------------------------------------------------------------------------
# Aadhaar (Verhoeff checksum)
# ---------------------------------------------------------------------------

def aadhaar_check_digit(base11: str) -> int:
    """Return the Verhoeff check digit for an 11-digit base."""
    digits = re.sub(r"\D", "", base11)
    if len(digits) != 11:
        raise ValueError(f"expected 11 digits, got {len(digits)}")
    return verhoeff.check_digit(digits)


def is_valid_aadhaar(value: str | None) -> bool:
    """Verhoeff-validate a full 12-digit Aadhaar."""
    digits = re.sub(r"\D", "", str(value or ""))
    return len(digits) == 12 and verhoeff.passes(digits)


_MASKED_RE = re.compile(r"^(?:X{4}\s?){2}\d{4}$", re.IGNORECASE)
_MASKED_WRONG_LENGTH_RE = re.compile(r"^X{5,}\d{4}$", re.IGNORECASE)


def validate_aadhaar(value: str | None) -> ValidationResult:
    """Validate an Aadhaar field.

    By the time a value reaches here it has normally been masked, so only the last 4
    digits remain and the checksum is unverifiable by construction. That is the
    privacy/verifiability trade-off ClauseIQ deliberately makes: masking wins.
    The checksum is verified once, pre-masking, in the ingestion path.
    """
    if not value:
        return _fail("Aadhaar is absent")
    v = str(value).strip()
    if _MASKED_RE.match(v.replace("  ", " ")):
        return ValidationResult("pass", "masked Aadhaar, last 4 digits present")
    compact = re.sub(r"[\s\-]", "", v)
    if _MASKED_WRONG_LENGTH_RE.match(compact) and len(compact) != 12:
        # Masking keeps the length, so a dropped or doubled digit is still caught here.
        return _fail(f"Aadhaar has {len(compact)} digits, expected 12")
    digits = re.sub(r"\D", "", v)
    if len(digits) == 12:
        if is_valid_aadhaar(digits):
            return ValidationResult("pass", "Verhoeff checksum valid")
        return _fail("Aadhaar failed the Verhoeff checksum")
    if len(digits) == 4:
        return ValidationResult("pass", "last 4 digits only")
    return _fail(f"Aadhaar has {len(digits)} digits, expected 12 (or a masked form)")


# ---------------------------------------------------------------------------
# Passport
# ---------------------------------------------------------------------------

PASSPORT_RE = re.compile(r"^[A-PR-WYa-pr-wy][0-9]{7}$")


def validate_passport(value: str | None) -> ValidationResult:
    if not value:
        return _fail("passport number is absent")
    v = str(value).strip().upper().replace(" ", "")
    if not PASSPORT_RE.match(v):
        return _fail(f"passport {v!r} does not match one letter plus 7 digits")
    return PASS


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

_DATE_FORMATS = (
    "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y",
    "%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%d/%m/%y", "%d-%b-%Y",
)


def parse_indian_date(value: str | None) -> date | None:
    """Parse the date formats these documents actually use. Day-first throughout.

    Returns None when unparseable, and for a bare year returns 1 July of that year as
    a midpoint: Aadhaar often prints only a year of birth, and rejecting it outright
    would mark a correct extraction as a failure.
    """
    if not value:
        return None
    v = str(value).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    if re.fullmatch(r"(19|20)\d{2}", v):
        return date(int(v), 7, 1)
    return None


def validate_date(
    value: str | None,
    *,
    allow_future: bool = False,
    must_be_future: bool = False,
    today: date | None = None,
) -> ValidationResult:
    if not value:
        return _na("date absent")
    parsed = parse_indian_date(value)
    if parsed is None:
        return _fail(f"date {value!r} is not in a recognised format")
    now = today or date.today()
    if must_be_future and parsed < now:
        return _fail(f"date {parsed.isoformat()} is in the past (expired)")
    if not allow_future and not must_be_future and parsed > now:
        return _fail(f"date {parsed.isoformat()} is in the future")
    if parsed.year < 1900:
        return _fail(f"date {parsed.isoformat()} is implausibly old")
    return PASS


# ---------------------------------------------------------------------------
# Numbers and loan arithmetic
# ---------------------------------------------------------------------------

def parse_amount(value: str | None) -> float | None:
    """Parse a rupee amount, tolerating separators, symbols and Indian grouping."""
    if value is None:
        return None
    v = str(value)
    v = re.sub(r"(?i)\b(rs\.?|inr|rupees)\b", "", v)
    v = v.replace("₹", "").replace(",", "").replace("/-", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", v)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def emi_for(principal: float, annual_rate_pct: float, tenure_months: int) -> float:
    """Standard reducing-balance EMI.

    ``EMI = P*r*(1+r)^n / ((1+r)^n - 1)`` with ``r`` the monthly rate. A zero rate
    degrades to simple division rather than dividing by zero.
    """
    if tenure_months <= 0:
        raise ValueError("tenure_months must be positive")
    r = annual_rate_pct / 12.0 / 100.0
    if abs(r) < 1e-12:
        return principal / tenure_months
    factor = (1.0 + r) ** tenure_months
    return principal * r * factor / (factor - 1.0)


def validate_emi(
    principal: str | float | None,
    annual_rate: str | float | None,
    tenure: str | int | None,
    emi: str | float | None,
    tolerance_pct: float = 2.0,
) -> ValidationResult:
    """Check that the stated EMI reconciles with principal, rate and tenure.

    Tolerance defaults to 2 percent, which absorbs the rounding lenders apply to a
    published instalment without letting a genuinely wrong figure through.
    """
    p = parse_amount(principal) if not isinstance(principal, float) else principal
    rate = parse_amount(annual_rate) if not isinstance(annual_rate, float) else annual_rate
    n_raw = parse_amount(tenure) if not isinstance(tenure, int) else float(tenure)
    e = parse_amount(emi) if not isinstance(emi, float) else emi

    missing = [
        name for name, val in
        (("principal", p), ("rate", rate), ("tenure", n_raw), ("emi", e))
        if val is None
    ]
    if missing:
        return _na(f"cannot reconcile EMI, missing: {', '.join(missing)}")
    if n_raw is None or n_raw <= 0:
        return _fail(f"tenure {n_raw} is not positive")

    expected = emi_for(float(p), float(rate), int(n_raw))
    if expected <= 0:
        return _fail("computed EMI is not positive")
    drift = abs(float(e) - expected) / expected * 100.0
    if drift > tolerance_pct:
        return _fail(
            f"EMI {float(e):,.2f} does not reconcile: expected ~{expected:,.2f} "
            f"for principal {float(p):,.0f} at {float(rate)}% over {int(n_raw)} months "
            f"({drift:.1f}% off, tolerance {tolerance_pct}%)"
        )
    return ValidationResult("pass", f"EMI reconciles within {drift:.2f}%")


# ---------------------------------------------------------------------------
# Name matching
# ---------------------------------------------------------------------------

def name_similarity(a: str | None, b: str | None) -> float:
    """Token-set Jaccard similarity over normalised names, 0.0 to 1.0.

    Token-set rather than edit distance because the real failure mode across Indian
    BFSI documents is a dropped or reordered middle name or an expanded initial, not
    a character typo.
    """
    from clauseiq.entities import normalise_name

    ta = {t for t in normalise_name(a).split() if t}
    tb = {t for t in normalise_name(b).split() if t}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def validate_name_match(
    value: str | None, reference: str | None, threshold: float = 0.6
) -> ValidationResult:
    """Compare a name with one supplied reference name, not with other documents."""
    if not value or not reference:
        return _na("no reference name to compare against")
    score = name_similarity(value, reference)
    if score >= 0.999:
        return ValidationResult("pass", "name matches reference exactly")
    if score >= threshold:
        return ValidationResult("pass", f"name matches reference (similarity {score:.2f})")
    return _fail(
        f"name {value!r} does not match reference {reference!r} (similarity {score:.2f})"
    )


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def validate_field(
    name: str, kind: str, value: str | None, *, context: dict | None = None
) -> ValidationResult:
    """Validate one field by its declared ``kind``.

    ``context`` carries cross-field and reference information: the sibling field
    values for EMI reconciliation, and ``reference_name`` for name matching.
    """
    ctx = context or {}

    if kind == "pan":
        return validate_pan(value)
    if kind == "ifsc":
        return validate_ifsc(value)
    if kind == "aadhaar":
        return validate_aadhaar(value)
    if kind == "passport":
        return validate_passport(value)
    if kind == "date":
        # Expiry dates must be in the future; everything else must not be.
        if "expiry" in name:
            return validate_date(value, must_be_future=True, today=ctx.get("today"))
        base = validate_date(value, today=ctx.get("today"))
        # A utility bill is proof of address only while it is recent, so staleness is a
        # failure and not a remark. Applied only where a maximum age is supplied, so a
        # sanction date or a date of birth is never treated as expiring.
        max_age = ctx.get("max_age_days")
        if base.ok and max_age:
            parsed = parse_indian_date(value)
            if parsed is not None:
                age = ((ctx.get("today") or date.today()) - parsed).days
                if age > int(max_age):
                    return _fail(
                        f"document dated {parsed.isoformat()} is {age} days old, "
                        f"beyond the {int(max_age)} day window for proof of address"
                    )
        return base
    if kind == "amount":
        amt = parse_amount(value)
        if amt is None:
            return _fail("amount absent or unparseable") if value else _na("amount absent")
        if amt <= 0:
            return _fail(f"amount {amt} is not positive")
        return PASS
    if kind == "rate":
        rate = parse_amount(value)
        if rate is None:
            return _na("rate absent") if not value else _fail("rate unparseable")
        if not 0.0 <= rate <= 60.0:
            return _fail(f"interest rate {rate}% is outside a plausible 0-60% band")
        return PASS
    if kind == "int":
        n = parse_amount(value)
        if n is None:
            return _na("value absent") if not value else _fail("not an integer")
        if n <= 0 or n != int(n):
            return _fail(f"{value!r} is not a positive whole number")
        return PASS
    if kind == "name":
        if not value:
            return _na("name absent")
        if ctx.get("reference_name"):
            return validate_name_match(value, ctx["reference_name"])
        if not re.search(r"[A-Za-z]{2}", str(value)):
            return _fail(f"name {value!r} contains no alphabetic content")
        return _na("no reference name to cross-check against")

    if not value:
        return _na("field absent")
    return _na(f"no rule covers kind {kind!r}")
