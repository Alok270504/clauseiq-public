"""Aadhaar minimisation: one matcher, used everywhere a number could appear.

DPDP Act 2023 data-minimisation posture: full Aadhaar numbers are masked at *ingestion*,
not at display, so artifacts, logs and database rows hold only the last four digits.

``find_aadhaar`` is the single definition of "this looks like an Aadhaar number". Text
masking, the persistence guard, log formatting, the page-image masker and
``scripts/check_privacy.py`` all call it. An earlier version had one pattern for detecting
a number and a narrower one for masking it, so a number written as four digits then eight
was reported as found and then passed to the model in full. Two definitions will always drift apart like that.

The two usual ways of writing the number, twelve digits together or 4-4-4 with a space or a
hyphen, are always masked. Anything else is masked when the checksum confirms it, which it
does for every real number that was read correctly, or when it comes straight after the word
Aadhaar. Without that condition, account numbers and columns of amounts were masked too.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import accumulate, groupby
from typing import Any

from clauseiq import verhoeff

MASK_PREFIX = "XXXX XXXX "

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# Stands in for anything already dealt with. A letter, so that nothing matches across it, but
# not an ASCII one, so that it does not count as part of an identifier either.
_GONE = "\u0436"
# Whatever can separate digits: spaces, dashes, box borders, specks, soft hyphens, line breaks.
_SEP = r"[\W_]{1,6}"

# Letters OCR commonly returns in place of a digit. The audit found tesseract doing exactly
# this on nine scans, reading 0 as O in an IFSC code.
_LOOKALIKES = str.maketrans("OoQDIlSBZ", "000011582")
_GROUP = re.compile(r"[\dOoQDIlSBZ]{4}")
_GROUPS = re.compile(rf"(?<!\d){_GROUP.pattern}(?:{_SEP}{_GROUP.pattern}){{2,}}(?!\d)")

# 12 consecutive digits as a standalone token.
#
# The boundaries exclude letters as well as digits, which matters more than it looks. A
# 64-character SHA-256 hash routinely contains a 12-digit run bounded by hex letters
# ("...a54d713495810628e265...") and an earlier version flagged every hash in the audit log
# as an Aadhaar leak. A privacy guard that cries wolf on hashes is a guard that gets
# switched off, so precision here is a safety property, not a nicety.
_TOGETHER = re.compile(r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])")
# The same with letters touching it, as when a narrow table cell runs into the next one.
_TOUCHING = re.compile(r"(?<!\d)\d{12}(?!\d)")
# One digit per box, as bank forms print it.
_BOXED = re.compile(rf"(?<![0-9A-Za-z])\d(?!\d)(?:{_SEP}\d(?!\d)){{11,}}(?![A-Za-z])")
_SPACED = re.compile(
    r"(?<![0-9A-Za-z])\d+(?:[ \t\u00a0\-\u2010-\u2015]{1,3}\d+)+(?![0-9A-Za-z])"
)

_AADHAAR = r"(?:aadhaa?r|adhaa?r|\buid(?:ai)?|आधार)"
_MENTIONS_AADHAAR = re.compile(rf"{_AADHAAR}|unique id", re.IGNORECASE)
# "Aadhaar No :" and the like, with nothing else between it and the digits.
_LABEL = rf"{_AADHAAR}(?:[\W_]{{0,3}}(?:card|number|num|nos?|id))*[\W_]{{0,12}}"
_AFTER_LABEL = re.compile(rf"{_LABEL}(\d(?:[\W_]{{0,6}}\d){{10,12}})(?!\d)", re.IGNORECASE)
# A row of figures from a table, "100.0 100.0 100.0", whose digits also fall into fours.
_DECIMALS = re.compile(r"\d{2,3}\.\d{1,2}(?:[\s|%]+\d{2,3}\.\d{1,2})+")
_LABEL_JUST_BEFORE = re.compile(rf"{_LABEL}$", re.IGNORECASE)
_VID_JUST_BEFORE = re.compile(r"\b(?:vid|virtual id)\b[^\d]{0,10}$", re.IGNORECASE)

# Things made of digits that are certainly not an unmasked Aadhaar number. They are blanked
# before matching, because a date printed just before the number would otherwise supply the
# first four digits and leave the last eight of the real number showing.
_NOT_A_NUMBER = re.compile(
    r"(?<!\d)(?:0?[1-9]|[12]\d|3[01])([/.\-])(?:0?[1-9]|1[0-2])\1(?:19|20)\d{2}(?!\d)"
    r"|(?<!\d)(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)"
    r"|\+\s?91[\s\-]?[6-9]\d{4}[\s\-]?\d{5}(?!\d)"                         # +91 mobile
    r"|(?<![0-9A-Za-z])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])(?=\d*[a-f])[0-9a-f]{16,}(?![0-9A-Za-z])"             # UUID, hash
)
# A number that is already masked, with whatever two groups of four follow it.
_MASKED = re.compile(
    r"(?<![Xx*•])(?<![Xx*•][ \-])[Xx*•]{4}[ \-]?[Xx*•]{3,5}([ \-]?[Xx*•]{4})?[ \-]?"
    rf"(\d{{4}})(?!\d)(?=({_SEP}\d{{4}}{_SEP}\d{{4}}(?!\d))?)"
)

# File names glue digits to letters and underscores, and are never hashes we rely on, so
# these have no letter boundary.
_IN_A_NAME = re.compile(r"(?<!\d)\d{4}(?:[\W_]{0,3}\d{4}){2,}(?!\d)")
_ODDLY_IN_A_NAME = re.compile(r"(?<!\d)\d(?:[\W_]{0,4}\d){11}(?!\d)")


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

Span = tuple[int, int]


@dataclass(frozen=True)
class AadhaarMatch:
    """One number found in a piece of text."""

    start: int
    end: int
    visible_from: int       # offset of the four digits that may stay visible, up to ``end``
    masked: str
    # Checksum verdict. None when it says nothing: a Virtual ID, a misread or a guess.
    valid: bool | None


def _digits(text: str) -> str:
    """The digits in ``text``, with the letters OCR confuses with them read as digits."""
    return "".join(str(int(ch)) for ch in text.translate(_LOOKALIKES) if ch.isdecimal())


def _blank_masked(m: re.Match[str]) -> str:
    """Blank an already masked number, unless it is a placeholder in front of a real one.

    Forms print ``XXXX XXXX XXXX`` as a hint, and the page masker prints it over a number it
    has covered. Read in sequence, the next real number then looks like its last four digits.
    """
    if m[3] and (m[1] or verhoeff.passes(_digits(m[2] + m[3]))):
        return m.group()
    return _GONE * len(m.group())


def _match(text: str, start: int, end: int, valid: bool | None) -> AadhaarMatch:
    """Describe ``text[start:end]``, whose last four digits stay visible."""
    positions = [i for i in range(start, end) if text[i].translate(_LOOKALIKES).isdecimal()]
    digits, n = _digits(text[start:end]), len(positions)
    if n % 4 == 0:
        masked = "XXXX " * (n // 4 - 1) + digits[-4:]
    else:
        # The count is kept, so the validator can still say that a digit is missing.
        masked = "X" * (n - 4) + " " + digits[-4:]
    return AadhaarMatch(start, end, positions[-4], masked, valid)


def _shaped_like_one(sizes: list[int]) -> bool:
    """True when groups of these sizes are 4-4-4, however OCR split, joined or misread them."""
    edges, n = set(accumulate(sizes[:-1])), sum(sizes)
    if n == 12:
        return edges <= {4, 8} or edges >= {4, 8}
    # One digit lost or doubled.
    return n in (11, 13) and (
        set(sizes) == {1} or len(sizes) == 3 and all(3 <= size <= 5 for size in sizes)
    )


def _grouped(text: str, loose: bool) -> Iterator[AadhaarMatch]:
    """Yield numbers written as groups of four."""
    for run in _GROUPS.finditer(text):
        groups = [m.span() for m in _GROUP.finditer(text, *run.span()) if _is_group(m.group())]
        # First the usual form: groups on one line, one space or hyphen apart.
        stretches: list[list[Span]] = []
        for span in groups:
            if stretches and text[stretches[-1][-1][1]:span[0]] in (" ", "-"):
                stretches[-1].append(span)
            else:
                stretches.append([span])
        taken: set[Span] = set()
        unconfirmed: set[Span] = set()
        for stretch in stretches:
            found = _untangle(text, stretch, loose) if len(stretch) >= 3 else []
            yield from found
            if found:
                taken.update(stretch)
                if not any(m.valid for m in found):
                    unconfirmed.update(stretch)
        # Then any other separator, where only the checksum can tell a number from a column
        # of amounts or a policy number with slashes in it.
        for free, part in groupby(groups, key=lambda span: span not in taken):
            if free:
                part = list(part)
                yield from _settle(text, part, _passing(text, part))
        # A set that passes may run into groups already taken, such as two years after a widely
        # spaced number. What is left of it is hidden as well, unless it only follows a number
        # that is confirmed, like the house number at the start of the next line.
        spill = {
            span for i in _passing(text, groups) for span in groups[i:i + 3]
            if groups[i + 2] in taken or unconfirmed.intersection(groups[i:i + 3])
        }
        yield from (AadhaarMatch(*span, span[1], "XXXX", None) for span in spill - taken)


def _passing(text: str, groups: list[Span]) -> list[int]:
    """Where three groups in a row pass the checksum."""
    digits = [_digits(text[a:b]) for a, b in groups]
    return [i for i in range(len(groups) - 2) if verhoeff.passes("".join(digits[i:i + 3]))]


def _settle(
    text: str, groups: list[Span], starts: list[int], valid: bool | None = True
) -> list[AadhaarMatch]:
    """Turn sets of three groups, given by where they start, into numbers.

    About one set in ten passes the checksum by chance. When two that overlap both do, the
    first is taken, or the second if a year comes first, and the group left over is hidden.
    """
    chosen: list[int] = []
    for i in starts:
        if chosen and i < chosen[-1] + 3:
            if i == chosen[-1] + 1 and _is_year(text, groups[chosen[-1]]):
                chosen[-1] = i
        else:
            chosen.append(i)
    used = {j for i in chosen for j in (i, i + 1, i + 2)}
    doubtful = {j for i in starts for j in (i, i + 1, i + 2)} - used
    return [_match(text, groups[i][0], groups[i + 2][1], valid) for i in chosen] + [
        AadhaarMatch(*groups[j], groups[j][1], "XXXX", None) for j in doubtful
    ]


def _is_year(text: str, group: Span) -> bool:
    return text[group[0]:group[0] + 2] in ("19", "20")


def _is_group(chars: str) -> bool:
    """Four characters that are mostly digits. "BOSS" and "SB12" are not.

    A font whose 0 is read as O does it to every zero, so those are not counted as misreads.
    """
    return bool(re.search(r"\d", chars)) and sum(c.isdecimal() or c in "Oo" for c in chars) >= 3


def _untangle(text: str, groups: list[Span], loose: bool) -> list[AadhaarMatch]:
    """Find the number, or numbers, in three or more groups printed in a row.

    With more than three, a year, a house number, a helpline or a second number stands beside
    it, and the checksum says which three belong together. The rest are left alone. When it
    confirms none, the first three are taken as before and the rest are hidden too.
    """
    starts = _passing(text, groups)
    start, end = groups[0][0], groups[-1][1]
    # A letter read as a digit means the checksum can confirm a number but not condemn it.
    certain = all(text[a:b].isdecimal() for a, b in groups)
    if len(groups) == 4 and verhoeff.passes(_digits(text[start:end])) and (
        not starts or _VID_JUST_BEFORE.search(text[max(0, start - 20):start])
    ):
        return [_match(text, start, end, None)]             # a 16-digit Virtual ID
    if starts:
        found = _settle(text, groups, starts)
        if starts != [0] or len(groups) == 3 or not _is_year(text, groups[0]):
            return found
        # A year in front that completes a set by chance leaves the number itself unconfirmed.
        return found + [AadhaarMatch(*span, span[1], "XXXX", None) for span in groups[3:]]
    labelled = _LABEL_JUST_BEFORE.search(text[max(0, start - 60):start])
    if len(groups) == 3 and not (certain or loose or labelled):
        return []
    starts = list(range(int(len(groups) > 3 and _is_year(text, groups[0])), len(groups) - 2, 3))
    used = {j for i in starts for j in (i, i + 1, i + 2)}
    return _settle(text, groups, starts, False if certain else None) + [
        AadhaarMatch(*span, span[1], "XXXX", None)
        for j, span in enumerate(groups) if j not in used
    ]


def mentions_aadhaar(text: str) -> bool:
    return bool(_MENTIONS_AADHAAR.search(text))


def find_aadhaar(text: str | None, *, loose: bool = False) -> list[AadhaarMatch]:
    """Return every Aadhaar-looking number in ``text``, in order.

    ``loose`` also accepts misread and oddly split numbers without a label or a checksum to
    back them. It suits a page image, where neighbouring words have already been checked to
    sit close together, and a short comment typed by a reviewer.
    """
    if not text:
        return []
    found: list[AadhaarMatch] = []
    # Offsets are preserved throughout: anything dealt with is overwritten, not removed.
    work = _MASKED.sub(_blank_masked, text)
    work = _NOT_A_NUMBER.sub(lambda m: _GONE * len(m.group()), work)
    mentions = loose or bool(_MENTIONS_AADHAAR.search(text))

    def take(matches: Iterable[AadhaarMatch]) -> None:
        nonlocal work
        for m in list(matches):
            found.append(m)
            work = work[:m.start] + _GONE * (m.end - m.start) + work[m.end:]

    def confirmed(pattern: re.Pattern[str], lengths: tuple[int, ...] = (12,)) -> Iterator[AadhaarMatch]:
        for m in pattern.finditer(work):
            digits = _digits(m.group())
            if len(digits) in lengths and verhoeff.passes(digits):
                yield _match(work, *m.span(), True if len(digits) == 12 else None)

    take(_grouped(work, loose))
    take(_match(work, *m.span(), verhoeff.passes(_digits(m.group())))
         for m in _TOGETHER.finditer(work))
    for m in list(_AFTER_LABEL.finditer(work)):
        digits, sizes = _digits(m[1]), [len(part) for part in re.findall(r"\d+", m[1])]
        passes = len(digits) == 12 and verhoeff.passes(digits)
        if passes or _shaped_like_one(sizes) and not _DECIMALS.fullmatch(m[1]):
            take([_match(work, *m.span(1), passes or None)])
    take(confirmed(_BOXED, (12, 16)))
    if mentions:
        take(confirmed(_TOUCHING))
    take(m for m in confirmed(_SPACED)
         if mentions or _shaped_like_one([len(part) for part in re.findall(r"\d+", work[m.start:m.end])]))
    if loose:
        take(_match(work, *m.span(), None) for m in _SPACED.finditer(work)
             if not re.search(r"\D{2}", m.group())
             and _shaped_like_one([len(part) for part in re.findall(r"\d+", m.group())]))
    return sorted(found, key=lambda m: m.start)


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------

def digits_only(value: str) -> str:
    """Strip everything that is not a digit."""
    return re.sub(r"\D", "", value or "")


def last4(value: str | None) -> str | None:
    """Return the last 4 digits of ``value``, or None when there are fewer than 4."""
    if value is None:
        return None
    d = digits_only(value)
    return d[-4:] if len(d) >= 4 else None


def mask_aadhaar(value: str | None) -> str | None:
    """Return a display-safe Aadhaar: ``"XXXX XXXX 9012"``.

    For a field that should hold an Aadhaar number. A value with a digit missing or added
    is masked too, keeping its length, so the validator still rejects it. Anything that is
    clearly something else is returned unchanged.
    """
    if value is None:
        return None
    n = len(digits_only(value))
    if n == 12:
        return MASK_PREFIX + digits_only(value)[-4:]
    if 9 <= n <= 16:
        return "X" * (n - 4) + " " + digits_only(value)[-4:]
    return value


def redact_aadhaar_in_text(text: str | None, *, loose: bool = False) -> str | None:
    """Replace every Aadhaar-looking number in free text with a masked form.

    Applied to page text, extracted source spans, reviewer comments, log lines and any
    other text on its way to disk. ``loose`` is explained in ``find_aadhaar``.
    """
    # Repeated because hiding one number can bring the digits either side of it into view of
    # another rule, and the guard must find nothing in text that has been through here.
    while text and (matches := find_aadhaar(text, loose=loose)):
        out, done = [], 0
        for m in matches:
            out += [text[done:m.start], m.masked]
            done = m.end
        text = "".join(out) + text[done:]
    return text


def hide_scattered(text: str, parts: Iterable[str]) -> str:
    """Hide a number whose parts are spread through the text, all but its last four digits.

    A number that wraps inside a table cell comes out with the next column in the middle of
    it: "1234 5678 Ravi Kumar", then "9010 12 Main Road". No pattern can tell that this is one
    number. The page masker can, from where the parts are printed, and passes them in.
    """
    *hidden, last = parts
    pattern = r"(?!\d)([\s\S]{1,200}?)(?<!\d)".join([*map(re.escape, hidden), re.escape(last)])
    return re.sub(
        rf"(?<!\d){pattern}(?!\d)",
        lambda m: "".join("X" * len(p) + gap for p, gap in zip(hidden, m.groups())) + last,
        text, count=1,
    )


def mask_in_name(name: str) -> str:
    """Mask a number inside a file name or document id, whatever it is glued to.

    Ends with the text rules, so that a cleaned name is never one the guard then refuses.
    """
    def _mask(m: re.Match[str]) -> str:
        d = digits_only(m.group())
        return "X" * (len(d) - 4) + d[-4:]

    name = _IN_A_NAME.sub(_mask, name)
    name = _ODDLY_IN_A_NAME.sub(
        lambda m: _mask(m) if verhoeff.passes(_digits(m.group())) else m.group(), name)
    return redact_aadhaar_in_text(name) or ""


def safe_name(name: str, content: bytes) -> str:
    """Mask a number in ``name`` and keep the result unique.

    Two people's files can mask to the same name, and the second would then overwrite the
    first one's page images and queue entry. A short hash of the file separates them. It is
    taken over the whole file, never over the number, which is short enough to guess.
    """
    masked = mask_in_name(name)
    if masked == name:
        return name
    return f"{masked}_sha{hashlib.sha256(content).hexdigest()[:8]}"


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------

def find_aadhaar_like(text: str | None) -> list[str]:
    """Return every Aadhaar-looking run in ``text`` as written.

    The result holds full numbers. Use ``scan_for_leaks`` for anything that gets printed.
    """
    return [text[m.start:m.end] for m in find_aadhaar(text)] if text else []


def scan_for_leaks(obj: Any, _path: str = "$") -> list[tuple[str, str]]:
    """Recursively scan a JSON-like structure for unmasked Aadhaar numbers.

    Returns a list of ``(json_path, masked_value)``. An empty list means clean. The value
    comes back masked because callers put it in error messages, and an error message is an
    output like any other.
    """
    found: list[tuple[str, str]] = []
    if isinstance(obj, str):
        found.extend((_path, m.masked) for m in find_aadhaar(obj))
    elif isinstance(obj, dict):
        for key, value in obj.items():
            where = f"{_path}.{redact_aadhaar_in_text(str(key))}"
            found.extend((f"{where} (key)", m.masked) for m in find_aadhaar(str(key)))
            found.extend(scan_for_leaks(value, where))
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(obj):
            found.extend(scan_for_leaks(value, f"{_path}[{i}]"))
    return found


def assert_no_full_aadhaar(obj: Any, context: str = "") -> None:
    """Raise if ``obj`` contains an unmasked Aadhaar. Called before every persist."""
    leaks = scan_for_leaks(obj)
    if leaks:
        where = ", ".join(f"{p} (ends {v[-4:]})" for p, v in leaks[:5])
        raise ValueError(mask_in_name(
            f"refusing to persist unmasked Aadhaar{' in ' + context if context else ''}: {where}"
        ))
