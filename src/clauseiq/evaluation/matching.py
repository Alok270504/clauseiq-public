"""Kind-aware comparison of a predicted value against a labelled one.

String equality is the wrong measure here and would make the headline accuracy numbers
meaningless. The model, told to copy "Rs. 25,00,000" exactly, returns "25,00,000"; told to
copy "60 months", it returns "60". Both are *correct readings* of the document. Scoring
them as errors would measure the model's willingness to echo a currency prefix, not its
ability to extract a loan principal, and would understate accuracy while hiding real
errors in the noise.

So comparison is per field ``kind``:

* ``amount`` / ``rate`` / ``int`` - parse both sides to a number and compare numerically
* ``date`` - parse both sides day-first and compare calendar dates
* ``name`` / ``address`` - compare on the normalised form, so case, honorifics and
  component order do not count as errors
* ``aadhaar`` - compare the last four digits, since that is all either side ever holds
* identifier kinds - compare case-insensitively with whitespace removed
* ``text`` - compare case-insensitively with whitespace collapsed

A prediction of null against a labelled value is a miss, and a predicted value against a
labelled null is a false positive. Both are counted; neither is quietly forgiven.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from clauseiq.entities import normalise_address, normalise_name
from clauseiq.privacy import last4
from clauseiq.validate.rules import parse_amount, parse_indian_date

MatchKind = Literal[
    "true_positive", "false_positive", "false_negative", "true_negative", "wrong_value"
]


@dataclass(frozen=True)
class MatchResult:
    matched: bool
    kind: MatchKind
    predicted: str | None
    expected: str | None
    detail: str = ""

    @property
    def counts_as_predicted(self) -> bool:
        """Did the system assert a value? Denominator for precision."""
        return self.kind in ("true_positive", "false_positive", "wrong_value")

    @property
    def counts_as_expected(self) -> bool:
        """Was there a value to find? Denominator for recall."""
        return self.kind in ("true_positive", "false_negative", "wrong_value")


def _blank(value: str | None) -> bool:
    return value is None or not str(value).strip()


def _norm_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def _norm_id(value: str) -> str:
    return re.sub(r"\s+", "", str(value)).upper()


def _numbers_equal(a: str, b: str, tolerance: float = 0.01) -> tuple[bool, str]:
    pa, pb = parse_amount(a), parse_amount(b)
    if pa is None or pb is None:
        return False, f"unparseable as a number: {a!r} vs {b!r}"
    return abs(pa - pb) <= tolerance, f"{pa} vs {pb}"


def values_match(kind: str, predicted: str | None, expected: str | None) -> MatchResult:
    """Compare a predicted value to a labelled one under ``kind``'s rules."""
    p_blank, e_blank = _blank(predicted), _blank(expected)

    if p_blank and e_blank:
        return MatchResult(True, "true_negative", predicted, expected, "both absent")
    if p_blank and not e_blank:
        return MatchResult(False, "false_negative", predicted, expected, "value missed")
    if not p_blank and e_blank:
        return MatchResult(
            False, "false_positive", predicted, expected,
            "value asserted where the document has none",
        )

    p, e = str(predicted), str(expected)

    if kind in ("amount", "rate"):
        ok, detail = _numbers_equal(p, e)
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, detail)

    if kind == "int":
        ok, detail = _numbers_equal(p, e, tolerance=0.0)
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, detail)

    if kind == "date":
        dp, de = parse_indian_date(p), parse_indian_date(e)
        if dp is None or de is None:
            ok = _norm_text(p) == _norm_text(e)
            detail = f"unparseable as a date, fell back to text: {p!r} vs {e!r}"
        else:
            ok = dp == de
            detail = f"{dp.isoformat()} vs {de.isoformat()}"
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, detail)

    if kind == "aadhaar":
        lp, le = last4(p), last4(e)
        ok = lp is not None and lp == le
        return MatchResult(
            ok, "true_positive" if ok else "wrong_value", p, e, f"last4 {lp} vs {le}"
        )

    if kind == "name":
        np_, ne_ = normalise_name(p), normalise_name(e)
        ok = np_ == ne_
        detail = f"{np_!r} vs {ne_!r}"
        if not ok:
            # RapidOCR drops some word spacing, returning "HardikSaini" where the
            # document prints "Hardik Saini". That is the same name, and a matcher that
            # calls it an extraction error is measuring whitespace rather than reading.
            # Compared only after the spaced forms disagree, so it can never merge two
            # genuinely different names.
            squashed_p, squashed_e = np_.replace(" ", ""), ne_.replace(" ", "")
            if squashed_p and squashed_p == squashed_e:
                ok = True
                detail += " (matched ignoring word spacing)"
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, detail)

    if kind == "address":
        ok = normalise_address(p) == normalise_address(e)
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, "normalised")

    if kind in ("pan", "ifsc", "passport", "account"):
        ok = _norm_id(p) == _norm_id(e)
        return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, "identifier")

    ok = _norm_text(p) == _norm_text(e)
    return MatchResult(ok, "true_positive" if ok else "wrong_value", p, e, "text")
