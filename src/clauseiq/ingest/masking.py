"""Covering Aadhaar numbers in page images, and hiding a page when one may be left.

Text masking protects what the pipeline reads. This protects what a person sees and what is
kept on disk: page images, and the copy of an uploaded PDF, which is rebuilt from them.

The rule is that a page is shown only if every number on it was found and covered:

1. **Read** the page. The PDF's own words give exact positions, and OCR sees what they miss,
   such as a card pasted in as a picture. A page holding a picture is read at all four
   right angles. Any line of writing that is not level is also cut out, measured, and read
   on its own at exactly its own angle. OCR garbles a card lying on its side or at a slant
   when there is level text around it, and is sometimes sure of the nonsense it returns.
2. **Cover** the first eight digits of every number, and any QR code. Older Aadhaar cards
   carry the full number in theirs.
3. **Read it again**, until nothing more is found.
4. **Cover what could not be read.** Handwriting, a stamp or another script may yield no
   words, so there is nothing to match. Writing that no reading accounts for is covered
   instead of trusted.
5. **Hide the whole page** if it still looks as though it holds a number nobody located.

Nothing here feeds back into extraction. The caller runs the existing OCR on the untouched
page first, so masking an image cannot change a measured result.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from itertools import takewhile
from typing import Any, Literal

from clauseiq.config import load_config
from clauseiq.ingest.ocr import Word, read_words
from clauseiq.logging_setup import get_logger
from clauseiq import verhoeff
from clauseiq.privacy import digits_only, find_aadhaar, mentions_aadhaar

log = get_logger("clauseiq.ingest.masking")

Box = tuple[int, int, int, int]
Status = Literal["clean", "masked", "withheld"]

RIGHT_ANGLES = (0, 90, 180, 270)

# What an Aadhaar card says about itself, in the English the OCR model can read.
_ISSUER = re.compile(r"government of india|unique identification", re.IGNORECASE)
_PERSON = re.compile(r"\b(?:fe)?male\b|\bdob\b|date of birth|year of birth", re.IGNORECASE)
_NUMBER_LABEL = re.compile(
    r"\W*(?:aadhaa?r|adhaar|uid(?:ai)?)\W*(?:card)?\W*(?:no|num|number)\b", re.IGNORECASE
)
# Labels of the other long numbers a form asks for one digit at a time.
_OTHER_FIELD = re.compile(
    r"account|\ba/?c\b|mobile|phone|\btel|\bpin|\bpan\b|ifsc|micr|policy|loan|customer|\bcif\b"
    r"|date|\bdob\b|amount|claim|member|folio|passport|licen|gst", re.IGNORECASE
)
_EDGE_MARKS = re.compile(r"^[^\w*•]+|[^\w*•]+$")
_ALREADY_MASKED = re.compile(r"[Xx*•]{3,8}\W{0,2}(?:[Xx*•]{3,8}\W{0,2}){0,2}\d{4}(?!\d)")


@dataclass(frozen=True)
class MaskedPage:
    """A page image that is safe to store and show."""

    image: Any                          # a PIL image
    status: Status
    reason: str | None = None           # why the page was withheld
    # Numbers whose parts are printed on separate lines, as those parts. For ingestion to
    # hide in the text as well. They hold full numbers, so they must go no further than that.
    scattered: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class _Reading:
    """The words on the page as read at one angle, in reading order."""

    words: list[Word]
    angle: float = 0
    size: tuple[int, int] = (0, 0)      # of the turned image

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass(frozen=True)
class _TurnedLine:
    """A line of writing that is not level, and the turn in degrees that would level it."""

    angle: float
    boxes: list[Box]


@dataclass(frozen=True)
class _Hit:
    """One number, as the words whose boxes hold any of its hidden digits."""

    words: list[Word]
    visible: list[Word]                 # the words left showing, its last four digits
    masked: str
    reading: _Reading
    confident: bool
    parts: tuple[str, ...] = ()         # set when the number is spread over separate lines


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def mask_page(
    image: Any, *, layer_words: list[Word] = (), rotation: int = 0, has_picture: bool = True,
) -> MaskedPage:
    """Return a version of ``image`` that is safe to store, or a placeholder.

    ``layer_words`` are the PDF's own words, positioned as on the page before its rotation
    flag turned it by ``rotation`` degrees. Any failure withholds the page: an image nobody
    managed to check is treated like one that failed the check.
    """
    try:
        size = image.size if rotation % 180 == 0 else image.size[::-1]
        layer = _Reading(list(layer_words), rotation, size)
        return _mask_page(image.convert("RGB"), layer, has_picture)
    except Exception as exc:
        log.warning("page withheld, it could not be checked: %s: %s", type(exc).__name__, exc)
        return withhold(image.size, "it could not be checked")


def withhold(size: tuple[int, int], reason: str) -> MaskedPage:
    """A plain page saying that the real one is hidden."""
    from PIL import Image, ImageDraw

    page = Image.new("RGB", size, (245, 245, 245))
    draw = ImageDraw.Draw(page)
    scale = max(12, size[0] // 45)
    lines = (("Page hidden", scale * 2), ("It may show an identity number that could not be", scale),
             ("found and covered. See the original document.", scale))
    y = size[1] // 3
    for text, height in lines:
        draw.text((size[0] // 2, y), text, font=_font(height), fill=(60, 60, 60), anchor="mm")
        y += height * 2
    return MaskedPage(page, "withheld", reason)


def find_numbers(image: Any) -> list[str]:
    """Return every number still readable in ``image``, masked, for the privacy check.

    Reports only what it can read, never what it suspects, so a page that has been through
    ``mask_page`` passes. Unlike the masker it ignores numbers of 11 or 13 digits: covering
    one costs nothing, but a check that raises false alarms is a check that gets ignored.
    Raises when there is no OCR engine to read with.
    """
    return [masked for _, masked in locate_numbers(image)]


def locate_numbers(image: Any) -> list[tuple[str, str]]:
    """``find_numbers``, with where on the page each one is: ``(place, masked number)``.

    The place is the middle of the number in whole percent of the page, so that a reviewed false
    alarm can be told from another number on the same page. The page is read several ways, so
    one number can be listed more than once.
    """
    image = image.convert("RGB")
    found = []
    for hit in _all_hits(_look(image, True, _turned_lines(image))):
        if hit.confident and hit.masked.startswith("XXXX "):
            boxes = [_upright(w.box, hit.reading, image.size) for w in hit.words + hit.visible]
            across = (min(b[0] for b in boxes) + max(b[2] for b in boxes)) / 2 / image.width
            down = (min(b[1] for b in boxes) + max(b[3] for b in boxes)) / 2 / image.height
            found.append((f"{across:.0%} across and {down:.0%} down", hit.masked))
    return found + [("in a barcode or QR code", m.masked) for m in _numbers_in_codes(image)]


# ---------------------------------------------------------------------------
# The procedure
# ---------------------------------------------------------------------------

def _mask_page(image: Any, layer: _Reading, has_picture: bool) -> MaskedPage:
    rounds = int(load_config().get("masking.max_rounds"))
    covered = _dense_blocks(image)
    for box in covered:
        _paint(image, box)

    # The PDF's words stay put when the picture changes, so they are searched only once.
    turned = _turned_lines(image) if has_picture else []
    readings = _look(image, has_picture, turned)
    hits, located = _hits(layer) + _all_hits(readings), False
    scattered = tuple({hit.parts for hit in hits if hit.parts})
    while hits and rounds:
        # The upright reading comes first and wins. Upside down, some numbers read as another
        # number, and covering that one too would hide the digits meant to stay visible.
        settled: list[Box] = []
        for hit in hits:
            located = located or hit.confident
            for word in hit.words:
                if not _inside(_upright(word.box, hit.reading, image.size), settled):
                    covered.append(_cover(image, word, hit.reading))
                    settled.append(covered[-1])
            if hit.confident:
                settled += [_upright(w.box, hit.reading, image.size) for w in hit.visible]
        readings = _look(image, has_picture, turned)
        hits, rounds = _all_hits(readings), rounds - 1
    if hits:
        return withhold(image.size, "a number was still readable after it was covered")

    if _numbers_in_codes(image):
        return withhold(image.size, "a QR code on it holds a full number")
    readings.insert(0, layer)
    # A page drawn entirely from the PDF's own words has nothing on it that is still unread.
    if has_picture and not located and (reason := _holds_an_unread_number(readings)):
        return withhold(image.size, reason)

    main = _main_reading(readings)
    readable = float(load_config().get("masking.min_readable_share"))
    # On a blurred photo OCR returns no words, or plenty and is sure of hardly any of them.
    sure = _sure_words(main)
    if len(main.words) >= 8 and sure < readable * len(main.words) or (
        not sure and not _is_blank(image)
    ):
        return withhold(image.size, "most of it could not be read")
    known = [_upright(w.box, layer, image.size) for w in layer.words if w.confidence]
    level = [r for r in readings if r.words and r.angle == main.angle]
    minimum = float(load_config().get("masking.min_word_confidence"))
    read_well = [
        _upright(w.box, r, image.size) for r in level for w in r.words if w.confidence >= minimum
    ]
    doubtful = [
        _upright(box, r, image.size)
        for r in level for box in _doubtful_rows(r, known, read_well)
    ]
    doubtful += [box for line in turned for box in _unproven(line, readings, covered, image.size)]
    unread = _unread_areas(image, readings, covered + doubtful)
    if unread is None:
        return withhold(image.size, "most of it could not be read")
    for box in doubtful + unread:
        _paint(image, box)
    status: Status = "masked" if covered or doubtful or unread else "clean"
    return MaskedPage(image, status, scattered=scattered)


def _look(image: Any, has_picture: bool, turned: list[_TurnedLine]) -> list[_Reading]:
    """Read the page as a whole, then each set of turned lines without the rest of it."""
    from PIL import Image

    readings = _read(image, RIGHT_ANGLES if has_picture else (0,))
    if has_picture and (bare := _without_rules(image)) is not None:
        # Bank forms print one digit per box, and OCR reads the box and not the digit.
        readings += _read(bare, (_main_reading(readings).angle,))
    angles = Counter(line.angle for line in turned for _ in line.boxes)
    # A drawing can hold lines at any number of angles. The longest are read, and the rest
    # are covered in the end, since nothing will have proved them harmless.
    for angle, _ in angles.most_common(int(load_config().get("masking.max_turned_angles"))):
        alone = Image.new("RGB", image.size, (255, 255, 255))
        for x0, y0, x1, y1 in (box for line in turned if line.angle == angle for box in line.boxes):
            alone.paste(image.crop((x0, y0, x1, y1)), (x0, y0))
        readings += _read(alone, (angle, angle + 180))
    return readings


def _read(image: Any, angles: Iterable[int]) -> list[_Reading]:
    """OCR the image at each angle. Tesseract is a separate process, so threads help."""
    from PIL import Image

    def one(angle: int) -> _Reading:
        turned = image.rotate(
            angle, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255)
        ) if angle else image
        return _Reading(read_words(turned), angle, turned.size)

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(one, angles))


def _all_hits(readings: list[_Reading]) -> list[_Hit]:
    return [hit for reading in readings for hit in _hits(reading)]


def _hits(reading: _Reading) -> list[_Hit]:
    """Find the numbers in one reading, and the words that hold their first eight digits.

    A word holding both a hidden and a visible digit is covered whole. Guessing where the
    ninth digit starts inside a box is not worth being wrong about.
    """
    minimum = float(load_config().get("masking.min_word_confidence"))
    words = reading.words

    def hit(hidden: Iterable[int], shown: Iterable[int], masked: str, parts=()) -> _Hit:
        covered = [words[i] for i in sorted(set(hidden))]
        visible = [words[i] for i in sorted(set(shown) - set(hidden))]
        sure = all(w.confidence >= minimum for w in covered + visible)
        return _Hit(covered, visible, masked, reading, sure, parts)

    hits = []
    for text, owner in _lines(words):
        for match in find_aadhaar(text, loose=True):
            hits.append(hit(
                (owner[c] for c in range(match.start, match.visible_from)),
                (owner[c] for c in range(match.visible_from, match.end)), match.masked,
            ))
    for row in _rows(words):
        # Three boxes of four, too far apart to be taken for one number on looks alone.
        four = [i for i in row if any(ch.isdigit() for ch in words[i].text)]
        text = [_EDGE_MARKS.sub("", words[i].text) for i in four]
        if len(four) == 3 and all(re.fullmatch(r"\d{4}", t) for t in text) and verhoeff.passes("".join(text)):
            hits.append(hit(four[:2], four[2:], "XXXX XXXX " + text[2]))
    for pieces in _wrapped(words):
        order = [i for piece in pieces for i in piece]
        # The last word is hidden too when it holds more than the last four digits.
        last = len(digits_only(words[order[-1]].text)) == 4
        hits.append(hit(
            order[:-1] if last else order, order[-1:],
            "XXXX XXXX " + digits_only(words[order[-1]].text)[-4:],
            tuple(digits_only(words[i].text) for i in order) if last else (),
        ))
    return hits


def _size(word: Word) -> int:
    """How tall the characters are, whichever way the word is turned."""
    width, height = word.box[2] - word.box[0], word.box[3] - word.box[1]
    return max(1, max(width, height) if len(word.text) == 1 else min(width, height))


def _gap(one: Word, other: Word) -> float:
    """The space between two words, in character heights."""
    a, b = one.box, other.box
    across, down = max(b[0] - a[2], a[0] - b[2]), max(b[1] - a[3], a[1] - b[3])
    return max(across, down) / min(_size(one), _size(other))


def _follows(word: Word, previous: Word) -> bool:
    """True when ``word`` continues the line ``previous`` is on."""
    a, b = previous.box, word.box
    shared = min(a[3], b[3]) - max(a[1], b[1])
    if shared > 0.5 * min(a[3] - a[1], b[3] - b[1]) and b[0] >= a[0]:
        return True
    return word.line is not None and word.line == previous.line    # a line standing on end


def _lines(words: list[Word]) -> Iterator[tuple[str, list[int]]]:
    """Yield the text of words that belong together, and which word each character came from.

    Reading order alone will not do. It runs the amounts in a table together, along a row or
    down a column, until they look like one long number. So digits join up only when they are
    printed as close together as the digits of one number are, or follow an Aadhaar label.
    """
    cfg = load_config()
    text, owner, digits = "", [], None
    for i, word in enumerate(words):
        has_digits = any(ch.isdigit() for ch in word.text)
        if i and text:
            joined = _follows(word, words[i - 1])
            if joined and has_digits and digits and not mentions_aadhaar(text):
                short = max(len(word.text), len(digits.text)) <= 3
                limit = cfg.get("masking.max_box_gap" if short else "masking.max_group_gap")
                joined = _gap(digits, word) <= float(limit)
            if not joined:
                yield text, owner
                text, owner, digits = "", [], None
            else:
                # Two spaces mark a gap wider than a space. The matcher then wants the
                # checksum to agree before it takes the digits for a number.
                space = " " if _gap(words[i - 1], word) <= float(cfg.get("masking.max_space")) else "  "
                text, owner = text + space, owner + [i - 1] * len(space)
        # Slanted digits come back in pieces with stray marks: "104: 7 3825 619 0". The marks
        # are blanked rather than removed, so that every character keeps its word.
        text += _EDGE_MARKS.sub(lambda m: " " * len(m.group()), word.text)
        owner += [i] * len(word.text)
        if has_digits:
            digits = word
        elif any(ch.isalpha() for ch in word.text):
            digits = None
    if text:
        yield text, owner


def _rows(words: list[Word]) -> list[list[int]]:
    """The words of each printed row, left to right, whatever order they were read in."""
    order = sorted(range(len(words)), key=lambda i: words[i].box[0])
    rows: list[list[int]] = []
    for i in order:
        a = words[i].box
        for row in sorted(rows, key=lambda r: -words[r[-1]].box[0]):
            b = words[row[-1]].box          # compared with its neighbour, as scans tilt a little
            if min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1]):
                row.append(i)
                break
        else:
            rows.append([i])
    return rows


def _wrapped(words: list[Word]) -> Iterator[list[list[int]]]:
    """Yield numbers broken over two or three lines of a table cell, as their pieces.

    Reading order puts the next column in the middle of such a number. The pieces are found
    by where they are printed: straight under one another, and passing the checksum.
    """
    near = float(load_config().get("masking.max_line_gap"))
    text = [_EDGE_MARKS.sub("", w.text) for w in words]
    fours = [i for i, t in enumerate(text) if re.fullmatch(r"\d{4}", t)]
    eights = [[i] for i, t in enumerate(text) if re.fullmatch(r"\d{8}", t)] + [
        [i, j] for i in fours for j in fours
        if i != j and _follows(words[j], words[i]) and 0 <= _gap(words[i], words[j]) <= 1
        and words[j].box[1] < words[i].box[3]
    ]

    def under(lower: list[int], upper: list[int]) -> bool:
        a = [f(words[i].box[k] for i in upper) for k, f in enumerate((min, min, max, max))]
        b = [f(words[i].box[k] for i in lower) for k, f in enumerate((min, min, max, max))]
        size = _size(words[upper[0]])
        aligned = min(abs(a[0] - b[0]), abs(a[2] - b[2]), abs(a[0] + a[2] - b[0] - b[2]) / 2) < size
        return aligned and -0.3 * size < b[1] - a[3] < near * size

    def passes(*pieces: list[int]) -> bool:
        return verhoeff.passes("".join(text[i] for piece in pieces for i in piece))

    for upper in eights:
        for lower in ([i] for i in fours):
            if under(lower, upper) and passes(upper, lower):
                yield [upper, lower]
            elif under(upper, lower) and passes(lower, upper):
                yield [lower, upper]
    stacked = [(a, b) for a in fours for b in fours if a != b and under([b], [a])]
    below, above = dict(stacked), {b: a for a, b in stacked}
    for a, b in stacked:
        c = below.get(b)
        # Longer stacks are columns of amounts, where one set in ten passes by chance.
        if c is not None and a not in above and c not in below and passes([a], [b], [c]):
            yield [[a], [b], [c]]


def scattered_numbers(words: list[Word]) -> tuple[tuple[str, ...], ...]:
    """The parts of each wrapped number, for hiding them in text when no image is made."""
    return tuple({hit.parts for hit in _hits(_Reading(words)) if hit.parts})


def _holds_an_unread_number(readings: list[_Reading]) -> str | None:
    """Say why a page with no located number probably holds one, or None.

    Mentioning Aadhaar is not enough. Consent forms, privacy notices and lists of accepted
    documents all do, and so does a card that arrived already masked.
    """
    minimum = float(load_config().get("masking.min_word_confidence"))
    if any(_ALREADY_MASKED.search(r.text) for r in readings):
        return None
    for reading in readings:
        if _names_its_issuer(reading) and _PERSON.search(reading.text):
            return "it looks like an Aadhaar card but the number could not be found"
        for i, word in enumerate(reading.words):
            following = reading.words[i:i + 4]
            if not _NUMBER_LABEL.match(" ".join(w.text for w in following)):
                continue
            beside = sorted(
                (w for w in _row(word, reading.words) if w.box[0] > word.box[2]),
                key=lambda w: w.box[0],
            )
            # "Aadhaar No ______  Mobile No 98765 43210": stop at the next field's label.
            beside = list(takewhile(
                lambda w: w.confidence < minimum or not re.search(r"[a-z]{3}", w.text), beside
            ))
            digits = sum(ch.isdigit() for w in beside for ch in w.text)
            if digits >= 5 or sum(w.confidence < minimum for w in beside) >= 3:
                return "it has an Aadhaar number field that could not be read"
    return None


def _names_its_issuer(reading: _Reading) -> bool:
    """True when the issuer's name starts a line, as on a card, and is not part of a sentence.

    A KYC form lists "Letter issued by the Unique Identification Authority of India" among
    the documents it accepts, next to boxes for the date of birth and sex.
    """
    minimum = float(load_config().get("masking.min_word_confidence"))
    owner = [i for i, w in enumerate(reading.words) for _ in range(len(w.text) + 1)]
    for match in _ISSUER.finditer(reading.text):
        i = owner[match.start()]
        first, before = reading.words[i], reading.words[i - 1] if i else None
        in_a_sentence = (
            before is not None and before.confidence >= minimum
            and sum(ch.isalpha() for ch in before.text) >= 2
            and _follows(first, before) and _gap(before, first) < 1.5
        )
        if not in_a_sentence:
            return True
    return False


def _row(word: Word, words: list[Word]) -> list[Word]:
    """The words on the same line of the page as ``word``, itself included."""
    middle, height = (word.box[1] + word.box[3]) / 2, word.box[3] - word.box[1]
    return [w for w in words if abs((w.box[1] + w.box[3]) / 2 - middle) < 1.6 * height]


def _sure_words(reading: _Reading) -> int:
    """How many words were read with confidence. A dash or a dot is not a word."""
    minimum = float(load_config().get("masking.min_word_confidence"))
    return sum(
        w.confidence >= minimum and any(ch.isalnum() for ch in w.text) for w in reading.words
    )


def _main_reading(readings: list[_Reading]) -> _Reading:
    """The reading at the angle most of the page is written at."""
    return max(readings, key=_sure_words)


def _apart(one: float, other: float) -> float:
    """Degrees between two directions. A line has no front, so 180 apart is the same."""
    return min((one - other) % 180, (other - one) % 180)


def _unproven(
    line: _TurnedLine, readings: list[_Reading], covered: list[Box], size: tuple[int, int]
) -> list[Box]:
    """The turned line's own boxes, unless a reading at its own angle made sense of it.

    A reading at any other angle proves nothing: it will happily return digits, just not the
    ones that are there. The exception is a column of short level words, which looks like a
    line standing on end. Those read well as they are, and are wider than they are tall.
    """
    minimum = float(load_config().get("masking.min_word_confidence"))

    def proves(word: Word, reading: _Reading) -> bool:
        if _apart(reading.angle, line.angle) < 4:
            return word.confidence >= minimum
        width, height = word.box[2] - word.box[0], word.box[3] - word.box[1]
        return (_apart(line.angle, 90) < 4 and _apart(reading.angle, 0) < 4
                and word.confidence >= 0.85 and width > 0.4 * height * len(word.text))

    proof = covered + [
        _upright(w.box, r, size) for r in readings for w in r.words if proves(w, r)
    ]

    def proven(box: Box) -> bool:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return any(x0 - 8 <= x <= x1 + 8 and y0 - 8 <= y <= y1 + 8 for x0, y0, x1, y1 in proof)

    return [] if sum(map(proven, line.boxes)) >= 0.7 * len(line.boxes) else line.boxes


def _doubtful_rows(reading: _Reading, known: list[Box], read_well: list[Box]) -> list[Box]:
    """Boxes over digits that could be an Aadhaar number nobody managed to read.

    Printed one digit per box, a number comes back in fragments at confidence zero, or with
    one of its digits missing or doubled. ``known`` are the PDF's own words, which need no
    reading, however badly OCR does on them. ``read_well`` are words that some look at the
    page was sure of. Boxes are upright, and a label that names another number clears a row.
    """
    minimum = float(load_config().get("masking.min_word_confidence"))
    words = [
        w for w in reading.words
        if not _inside(_upright(w.box, reading, reading.size), known)
    ]
    rows = [[words[i] for i in row] for row in _rows(words)]

    def is_other_field(row: list[Word], digits: list[Word]) -> bool:
        x0, y0, x1 = digits[0].box[0], digits[0].box[1], digits[-1].box[2]
        label = " ".join(w.text for w in row if w.box[2] <= x0)
        if not re.search(r"[A-Za-z]{2}", label):
            # Nothing to its left, so the label is printed above.
            label = " ".join(
                w.text for w in words if w.box[0] < x1 and w.box[2] > x0
                and 0 <= y0 - w.box[3] < 3 * _size(digits[0])
            )
        return bool(_OTHER_FIELD.search(label))

    found = []
    for row in rows:
        poor = [
            w for w in row
            if w.confidence < minimum and sum(ch.isalpha() for ch in w.text) < 2
            and any(ch.isdigit() for ch in w.text)
            and not _inside(_upright(w.box, reading, reading.size), read_well)
        ]
        candidates = [(poor, 9, 99)] + [(spread, 10, 14) for spread in _spread_digits(row)]
        for digits, least, most in candidates:
            count = sum(ch.isdigit() for w in digits for ch in w.text)
            if least <= count <= most and not is_other_field(row, digits):
                x0, y0, x1, y1 = (
                    f(w.box[i] for w in digits) for i, f in enumerate((min, min, max, max))
                )
                wide = 2 * (y1 - y0)    # the digits at the ends may not have been read at all
                found.append((x0 - wide, y0 - 6, x1 + wide, y1 + 6))
    return found


def _spread_digits(row: list[Word]) -> Iterator[list[Word]]:
    """Yield runs of digits set further apart than print ever is, as in boxes."""
    limit = float(load_config().get("masking.max_box_gap"))
    run: list[Word] = []
    # The smallest, because what is left of a box can make the digit in it look taller.
    size = min((_size(w) for w in row if any(ch.isdigit() for ch in w.text)), default=1)
    for word in row:
        text = _EDGE_MARKS.sub("", word.text)
        if not text:
            continue                    # a mark on its own, usually the side of a box
        spread = re.fullmatch(r"\d+", text) and (
            len(text) == 1 or word.box[2] - word.box[0] > 1.1 * size * len(text)
        )
        if spread and run and word.box[0] - run[-1].box[2] > limit * size:
            yield run
            run = []
        if spread:
            run.append(word)
        elif run:
            yield run
            run = []
    if run:
        yield run


# ---------------------------------------------------------------------------
# Pixels
# ---------------------------------------------------------------------------

@lru_cache(maxsize=128)
def _font(height: int) -> Any:
    from PIL import ImageFont

    return ImageFont.load_default(size=max(8, height))


def _paint(image: Any, box: Box) -> None:
    from PIL import ImageDraw

    ImageDraw.Draw(image).rectangle(box, fill=(205, 205, 205))


def _place(x: float, y: float, reading: _Reading, size: tuple[int, int]) -> tuple[float, float]:
    """Map a point on the turned image back onto the upright one."""
    angle = math.radians(reading.angle)
    dx, dy = x - reading.size[0] / 2, y - reading.size[1] / 2
    return (size[0] / 2 + dx * math.cos(angle) - dy * math.sin(angle),
            size[1] / 2 + dx * math.sin(angle) + dy * math.cos(angle))


def _upright(box: Box, reading: _Reading, size: tuple[int, int]) -> Box:
    """The upright box around ``box``, which was found on a turned image."""
    x0, y0, x1, y1 = box
    corners = [_place(x, y, reading, size) for x in (x0, x1) for y in (y0, y1)]
    xs, ys = [round(x) for x, _ in corners], [round(y) for _, y in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(box: Box, others: list[Box]) -> bool:
    """True when one of ``others`` already covers nearly all of ``box``."""
    x0, y0, x1, y1 = box
    for a0, b0, a1, b1 in others:
        shared = max(0, min(x1, a1) - max(x0, a0)) * max(0, min(y1, b1) - max(y0, b0))
        if shared >= 0.8 * max(1, (x1 - x0) * (y1 - y0)):
            return True
    return False


def _cover(image: Any, word: Word, reading: _Reading) -> Box:
    """Paint over a word and write X for each digit, lined up with the word.

    The label is what lets a later reading recognise the number as already masked.
    """
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = word.box
    # Narrow at the sides: the visible digits start one space to the right.
    tall, wide = max(4, (y1 - y0) // 4), max(2, (y1 - y0) // 10)
    x0, y0, x1, y1 = x0 - wide, y0 - tall, x1 + wide, y1 + tall
    patch = Image.new("RGB", (max(1, x1 - x0), max(1, y1 - y0)), (225, 225, 225))
    label = "X" * max(4, sum(ch.isalnum() for ch in word.text))
    height = int(patch.height * 0.75)
    while height > 8 and _font(height).getlength(label) > patch.width * 0.94:
        height -= 1
    ImageDraw.Draw(patch).text(
        (patch.width // 2, patch.height // 2), label,
        font=_font(height), fill=(20, 20, 20), anchor="mm",
    )
    shape = Image.new("L", patch.size, 255).rotate(-reading.angle, expand=True)
    patch = patch.rotate(-reading.angle, expand=True)
    x, y = _place((x0 + x1) / 2, (y0 + y1) / 2, reading, image.size)
    image.paste(patch, (round(x - patch.width / 2), round(y - patch.height / 2)), shape)
    return _upright((x0, y0, x1, y1), reading, image.size)


def _paper(grey: Any) -> Any:
    """How bright the paper is around each pixel, from the lightest thing within 9 mm."""
    import numpy as np
    from PIL import Image, ImageFilter

    small = grey.resize((max(1, grey.width // 8), max(1, grey.height // 8)), Image.BOX)
    small = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.BoxBlur(4))
    return np.asarray(small.resize(grey.size, Image.BILINEAR)).astype(float)


def _ink(image: Any) -> Any:
    """Where the page is clearly darker than the paper around it.

    Not darker than a fixed grey. In a photo taken in poor light the paper itself is darker
    than that, so the whole page counted as ink and none of it as writing.
    """
    import numpy as np

    grey = image.convert("L")
    paper = _paper(grey)
    share = float(load_config().get("masking.min_ink_contrast"))
    return paper - np.asarray(grey) > np.maximum(25, share * paper)


def _is_blank(image: Any) -> bool:
    """True when nothing is printed here, not even something too faint or blurred to be ink."""
    import numpy as np

    grey = image.convert("L")
    rows, cols = grey.height // 8, grey.width // 8
    darker = (_paper(grey) - np.asarray(grey))[:rows * 8, :cols * 8]
    # Averaged over small squares, so that the grain of a scan of an empty page cancels out.
    return float((darker.reshape(rows, 8, cols, 8).mean((1, 3)) > 8).mean()) < 0.002


def _rules(ink: Any) -> Any:
    """Which ink belongs to long straight lines, level or upright."""
    import numpy as np

    least = int(load_config().get("masking.min_rule_px"))

    def runs(a: Any) -> Any:
        """Where a row has at least ``least`` pixels of ink without a break."""
        if a.shape[1] <= least:
            return np.zeros_like(a)
        total = np.pad(a, ((0, 0), (1, 0))).cumsum(1)
        starts = total[:, least:] - total[:, :-least] == least
        edges = np.zeros((a.shape[0], a.shape[1] + 1), dtype=np.int32)
        edges[:, :starts.shape[1]] += starts
        edges[:, least:] -= starts
        return edges.cumsum(1)[:, :-1] > 0

    return runs(ink) | runs(ink.T).T


def _without_rules(image: Any) -> Any | None:
    """The page with its long straight lines painted out, or None when it has none."""
    import numpy as np
    from PIL import Image

    rules = _rules(_ink(image))
    if rules.mean() < 0.0005:
        return None
    wide = rules.copy()                 # one pixel more each way, for the soft edge of a line
    for step in (-1, 1):
        wide |= np.roll(rules, step, 0) | np.roll(rules, step, 1)
    pixels = np.asarray(image).copy()
    pixels[wide] = _paper(image.convert("L"))[wide][:, None]
    return Image.fromarray(pixels)


def _cells(dark: Any, cell: int) -> tuple[Any, Any, Any]:
    """Per cell: changes between light and dark along rows, along columns, and the share of ink."""
    import numpy as np

    rows, cols = dark.shape[0] // cell, dark.shape[1] // cell
    dark = dark[:rows * cell, :cols * cell]
    across = np.pad(dark[:, 1:] != dark[:, :-1], ((0, 0), (0, 1)))
    down = np.pad(dark[1:] != dark[:-1], ((0, 1), (0, 0)))

    def total(a: Any) -> Any:
        return a.reshape(rows, cell, cols, cell).sum((1, 3))

    return total(across), total(down), total(dark) / (cell * cell)


def _turned_lines(image: Any) -> list[_TurnedLine]:
    """Find lines of writing more than a few degrees off level, by the spread of their ink."""
    import numpy as np

    cfg = load_config()
    cell = 8                            # small enough to keep two lines of text apart
    dark = _ink(image)
    dark &= ~_rules(dark)               # the frame of a box has a direction, but says nothing
    _, _, ink = _cells(dark, cell)
    near = np.pad(ink > 0.06, 1)
    near = sum(np.roll(near, (i, j), (0, 1)) for i in (-1, 0, 1) for j in (-1, 0, 1))[1:-1, 1:-1] > 0
    lines: list[_TurnedLine] = []
    for area in _connected(near):
        ys, xs = np.array(area).T
        top, left = ys.min() * cell, xs.min() * cell
        inside = np.zeros((np.ptp(ys) + 1, np.ptp(xs) + 1), dtype=bool)
        inside[ys - ys.min(), xs - xs.min()] = True
        inside = inside.repeat(cell, 0).repeat(cell, 1)
        py, px = np.nonzero(inside & dark[top:top + inside.shape[0], left:left + inside.shape[1]])
        if len(px) < 50:
            continue
        spread, axes = np.linalg.eigh(np.cov(px, py))
        thin, long = np.sqrt(np.maximum(spread, 0))
        # Even ink along a line spreads to about 0.29 of its length. Thinner than a digit is a
        # ruled line.
        if long < 0.29 * int(cfg.get("masking.min_line_px")) or thin < 3:
            continue
        slack = float(cfg.get("masking.max_level_degrees"))
        single = long >= 2.5 * thin
        if single:
            angle = float(np.degrees(np.arctan2(axes[1, 1], axes[0, 1])))
        else:
            # Several lines close together, as on a card. The area has no direction of its own,
            # but its rows do.
            angle = _slope_of_rows(px, py)
        if angle is None or _apart(angle, 0) <= slack:
            continue
        if _apart(angle, 90) <= slack:
            angle = 90.0
        # Several level lines with ragged ends also spread at an angle. A slanted line is much
        # thinner across its own axis than the level box around it; a level block is not.
        elif single and np.ptp(np.percentile(px * axes[0, 0] + py * axes[1, 0], (1, 99))) > 0.75 * min(
            np.ptp(px), np.ptp(py)
        ):
            continue
        # Lines of the same card share an angle, so that they are read together.
        angle = next((other.angle for other in lines if _apart(other.angle, angle) < 3), angle)
        lines.append(_TurnedLine(angle, [
            (int(x) * cell, int(y) * cell, int(x + 1) * cell, int(y + 1) * cell)
            for y, x in area
        ]))
    return lines


def _slope_of_rows(px: Any, py: Any) -> float | None:
    """The angle at which this ink falls into the sharpest rows, or None when it has none."""
    import numpy as np

    step = max(1, len(px) // 6000)
    x, y = px[::step].astype(float), py[::step].astype(float)

    def sharpness(degrees: int) -> float:
        across = y * math.cos(math.radians(degrees)) - x * math.sin(math.radians(degrees))
        counts, _ = np.histogram(across, bins=max(4, int(np.ptp(across) // 3)))
        return float((counts.astype(float) ** 2).sum() / counts.sum() ** 2 * len(counts))

    scores = {degrees: sharpness(degrees) for degrees in range(-90, 90, 2)}
    best = max(scores, key=scores.__getitem__)
    clear = scores[best] > max(1.25 * float(np.median(list(scores.values()))), 1.05 * scores[0])
    return float(best) if clear else None


def _dense_blocks(image: Any) -> list[Box]:
    """Boxes covering QR-like blocks: black and white alternating in both directions."""
    import numpy as np

    need = int(load_config().get("masking.code_min_cells"))
    dark = _ink(image)
    boxes = []
    for cell in load_config().get("masking.code_cell_px"):
        across, down, ink = _cells(dark, cell)
        dense = (across >= 2 * cell) & (down >= 2 * cell) & (ink > 0.25) & (ink < 0.75)
        if min(dense.shape) < need:
            continue
        sums = np.pad(dense.astype(int).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        full = (sums[need:, need:] - sums[:-need, need:] - sums[need:, :-need]
                + sums[:-need, :-need]) >= 0.8 * need * need
        boxes += [
            (int(x - 1) * cell, int(y - 1) * cell,
             int(x + need + 1) * cell, int(y + need + 1) * cell)
            for y, x in zip(*np.where(full))
        ]
    return boxes


def _numbers_in_codes(image: Any) -> list[Any]:
    """Numbers held by a barcode or QR code that can still be decoded."""
    import pymupdf

    pixels = pymupdf.Pixmap(pymupdf.csRGB, *image.size, image.tobytes(), 0)
    return find_aadhaar(str(pymupdf.mupdf.fz_decode_barcode_from_pixmap(pixels.this, 0)))


def _unexplained(
    image: Any, readings: list[_Reading], covered: list[Box]
) -> tuple[list[list[tuple[int, int]]], int]:
    """Areas of writing that no reading accounts for, and how much writing there is in all.

    Both are in square cells. A badly read word still accounts for the ink under it, because
    covering it would hide the misread name or IFSC code that sent the document to a reviewer
    in the first place. That holds only at the angle the page is written at: writing turned
    the wrong way always reads badly.
    """
    import numpy as np

    cfg = load_config()
    minimum = float(cfg.get("masking.min_word_confidence"))
    doubtful = float(cfg.get("masking.min_doubtful_confidence"))
    main = _main_reading(readings)
    cell = int(cfg.get("masking.unread_cell_px"))
    across, down, _ = _cells(_ink(image), cell)
    # Writing has strokes in both directions within a cell. A ruled line has only one.
    writing = (across >= 0.75 * cell) & (down >= 0.75 * cell)
    explained = np.zeros_like(writing)
    boxes = covered + [
        _upright(w.box, r, image.size) for r in readings for w in r.words
        if w.confidence >= minimum
        # A scrap of two or three characters is what a slanted line comes back as.
        or r is main and w.confidence >= doubtful and sum(ch.isalnum() for ch in w.text) >= 4
    ]
    for x0, y0, x1, y1 in boxes:
        explained[max(0, (y0 - 12) // cell):max(0, (y1 + 12) // cell + 1),
                  max(0, (x0 - 12) // cell):max(0, (x1 + 12) // cell + 1)] = True
    return _connected(writing & ~explained), int(writing.sum())


def _unread_areas(
    image: Any, readings: list[_Reading], covered: list[Box]
) -> list[Box] | None:
    """Boxes over writing nobody could read, or None when that is most of the page."""
    cfg = load_config()
    cell = int(cfg.get("masking.unread_cell_px"))
    areas, writing = _unexplained(image, readings, covered)
    # A corner of a printed frame looks like writing but stands alone. Twelve digits do not.
    areas = [a for a in areas if len(a) >= int(cfg.get("masking.min_unread_cells"))]
    if sum(len(a) for a in areas) > float(cfg.get("masking.max_unread_share")) * writing:
        return None
    return [
        ((x - 1) * cell, (y - 1) * cell, (x + 2) * cell, (y + 2) * cell)
        for area in areas for y, x in area
    ]


def _connected(cells: Any) -> list[list[tuple[int, int]]]:
    """Group the set cells that touch, corners included."""
    import numpy as np

    left = {(int(y), int(x)) for y, x in zip(*np.where(cells))}
    groups = []
    while left:
        group, edge = [], [left.pop()]
        while edge:
            y, x = edge.pop()
            group.append((y, x))
            near = {(y + i, x + j) for i in (-1, 0, 1) for j in (-1, 0, 1)} & left
            left -= near
            edge += near
        groups.append(group)
    return groups
