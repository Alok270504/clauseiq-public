"""Normalised entity identifiers.

Data capture for roadmap item 2 (fraud-ring detection). Detecting that two
applications share an address or a phone number requires those values to normalise
to the same key despite formatting differences: "Flat 4B, MG Road" and
"flat 4-b mg rd" must collide, "9876543210" and "+91 98765 43210" must collide.

Nothing in the MVP consumes these beyond storing them. They exist so the graph can
be built later without re-extracting the corpus.
"""

from __future__ import annotations

import hashlib
import re

# Address tokens that carry no discriminating signal.
_ADDRESS_NOISE = {
    "flat", "no", "number", "door", "plot", "house", "building", "bldg", "apartment",
    "apt", "floor", "near", "opp", "opposite", "behind", "road", "rd", "street", "st",
    "lane", "ln", "cross", "main", "nagar", "colony", "sector", "phase", "block",
    "india", "dist", "district", "po", "ps", "the", "and",
}

_ABBREVIATIONS = {
    "rd": "road", "st": "street", "ln": "lane", "apt": "apartment",
    "bldg": "building", "opp": "opposite", "nr": "near", "pvt": "private",
    "ltd": "limited", "mr": "", "mrs": "", "ms": "", "shri": "", "smt": "",
}


def _tokenise(value: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (value or "").lower()) if t]


def normalise_name(value: str | None) -> str:
    """Lowercase, drop honorifics and punctuation, sort nothing (order matters)."""
    if not value:
        return ""
    tokens = [_ABBREVIATIONS.get(t, t) for t in _tokenise(value)]
    return " ".join(t for t in tokens if t)


# "4 B" and "4B" are the same flat. The tokeniser splits "4-B" into two tokens, so
# re-join a bare digit run followed by a single letter before comparing.
_FLAT_NUMBER = re.compile(r"\b(\d+)\s+([a-z])\b")


def normalise_address(value: str | None) -> str:
    """Normalise an address to a comparable key, dropping structural noise words."""
    if not value:
        return ""
    tokens = [_ABBREVIATIONS.get(t, t) for t in _tokenise(value)]
    joined = _FLAT_NUMBER.sub(r"\1\2", " ".join(t for t in tokens if t))
    kept = [t for t in joined.split() if t and t not in _ADDRESS_NOISE]
    # Sorted: address component order varies between documents for the same place.
    return " ".join(sorted(kept))


def normalise_phone(value: str | None) -> str:
    """Reduce an Indian phone number to its 10 significant digits."""
    if not value:
        return ""
    digits = re.sub(r"\D", "", value)
    if len(digits) > 10:
        digits = digits[-10:]          # strip +91 / 0 / STD prefixes
    return digits


_NORMALISERS = {
    "name": normalise_name,
    "address": normalise_address,
    "phone": normalise_phone,
}


def entity_id(kind: str, value: str | None) -> str | None:
    """Return a stable ``kind:hash`` identifier, or None when there is no value.

    The hash is truncated to 16 hex chars: collision risk is negligible at corpus
    scale and it keeps artifacts readable.
    """
    if value is None or not str(value).strip():
        return None
    normaliser = _NORMALISERS.get(kind)
    normalised = normaliser(value) if normaliser else " ".join(_tokenise(str(value)))
    if not normalised:
        return None
    digest = hashlib.sha256(f"{kind}|{normalised}".encode()).hexdigest()[:16]
    return f"{kind}:{digest}"


# Which extracted field names feed which entity kind, for automatic ID assignment.
FIELD_ENTITY_KINDS: dict[str, str] = {
    "full_name": "name",
    "name": "name",
    "applicant_name": "name",
    "borrower_name": "name",
    "insured_name": "name",
    "father_name": "name",
    "address": "address",
    "registered_address": "address",
    "communication_address": "address",
    "phone": "phone",
    "mobile": "phone",
    "mobile_number": "phone",
    "contact_number": "phone",
}
