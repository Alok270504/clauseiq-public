"""Corrections made by rule, after the model has answered and before anything is validated.

The model is told to copy what is printed. Two kinds of print are not the value a field asks
for, however faithfully they are copied:

* **Filler in an empty field.** A form with no nominee prints "Not declared", and the model
  returned that as the nominee's name. ``empty_wording`` stores a blank instead.
* **A name printed in parts.** A passport prints the surname above the given names, and the
  schema asks for one full name without saying in which order. ``name_order`` puts the given
  names first.

These are rules and not prompt text because the model was already inconsistent about both: it
copied the filler on 11 of 15 forms and left it out on the other 4. A rule gives the same
answer every time, and the saved model answers stay valid, since the prompt is part of the
cache key.

Neither rule can add a word the model did not return. A changed field keeps the model's own
answer in ``model_value`` and the rule's name in ``changed_by_rule``, so a reviewer sees both.
"""

from __future__ import annotations

import re
from collections import Counter

from clauseiq.config import load_config

# Rule name -> what it did, in words for a reviewer.
RULES = {
    "empty_wording": "the printed wording means the field was left empty",
    "name_order": "the page prints the parts of the name separately, and given names go first",
}

# Kinds in which "Nil" or a dash can mean zero.
_NUMBERS = ("amount", "rate", "int")


def correct(kind: str, value: str | None, page_text: str) -> tuple[str | None, str | None]:
    """Return the value to store, and the name of the rule that changed it, if one did.

    ``page_text`` is the text the model was given, which is where the parts of a name are
    looked up. It is not taken from the model's own quote, which sometimes holds only one part.
    """
    if not value:
        return value, None
    if _means_empty(kind, value):
        return None, "empty_wording"
    if kind == "name" and (ordered := _given_names_first(value, page_text)):
        return ordered, "name_order"
    return value, None


# ---------------------------------------------------------------------------
# Filler
# ---------------------------------------------------------------------------

def _words(text: str) -> list[str]:
    """Lower-case words without punctuation: "(N/A)" is ``["n", "a"]`` and "--" is ``[]``."""
    return re.findall(r"[^\W_]+", text.casefold())


def _means_empty(kind: str, value: str) -> bool:
    """True when the whole value is wording that stands for nothing."""
    cfg = load_config()
    wordings = list(cfg.get("corrections.empty_wording"))
    if kind not in _NUMBERS:
        wordings += cfg.get("corrections.empty_wording_except_amounts")
    words = _words(value)
    for wording in wordings:
        pattern = [p for part in wording.split() for p in (["*"] if part == "*" else _words(part))]
        if len(pattern) == len(words) and all(p in ("*", w) for p, w in zip(pattern, words)):
            return True
    return False


# ---------------------------------------------------------------------------
# Names printed in parts
# ---------------------------------------------------------------------------

def _key(word: str) -> str:
    """What a word is compared by, so that "D'SOUZA" is one word and "K." matches "K"."""
    return "".join(_words(word))


def _printed_after(labels: list[str], page_text: str, name: Counter[str]) -> list[str]:
    """The words of ``name`` printed straight after one of ``labels``.

    Reading stops at the first word that is not in the name, which is the next label. That
    works whether each label has its own line or OCR returned the page as a single line.
    """
    # The plural may be printed as "(s)", which OCR also returns as "(5)" or "{s)".
    pattern = "|".join(r"\W+".join(map(re.escape, label.split())) for label in labels)
    for label in re.finditer(rf"\b(?:{pattern})(?:s\b|[(\[{{]?\w[)\]}}]|\b)", page_text, re.I):
        left, found = name.copy(), []
        for word in page_text[label.end():].split():
            key = _key(word)
            if not key:
                continue                # the colon
            if not left[key]:
                break
            left[key] -= 1
            found.append(key)
        if found:
            return found
    return []


def _given_names_first(value: str, page_text: str) -> str | None:
    """The model's own words, reordered, or None when there is nothing to change.

    The page must print at least two parts under their own labels, and together they must be
    exactly the words the model returned. Anything else, such as another person's name, a part
    OCR could not read or a word the model left out, leaves the value alone.
    """
    words = [w for w in re.split(r"[\s,]+", value) if _key(w)]
    name = Counter(map(_key, words))
    parts = [
        _printed_after(labels, page_text, name)
        for labels in load_config().get("corrections.name_parts")
    ]
    order = [key for part in parts for key in part]
    if sum(map(bool, parts)) < 2 or Counter(order) != name:
        return None
    if order == [_key(w) for w in words]:
        return None
    # Taken from the model's answer and not from the page, so its spelling and case are kept.
    ordered = []
    for key in order:
        word = next(w for w in words if _key(w) == key)
        words.remove(word)
        ordered.append(word)
    return " ".join(ordered)
