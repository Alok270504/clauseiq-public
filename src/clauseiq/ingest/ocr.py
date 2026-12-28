"""OCR engines, with automatic selection.

Two engines are supported and the better one is used when it is present.

* **tesseract** (preferred) - the standard engine, and the one that handles word spacing
  correctly. It needs a system binary, and on some macOS configurations Homebrew builds it
  and its X11 dependency chain from source, which takes the better part of an hour.
* **RapidOCR** (fallback) - pip-installable ONNX, no system dependencies, installs in
  seconds and reads these documents at high confidence. Its weakness is word spacing: it
  returns ``HardikSaini`` where tesseract returns ``Hardik Saini``.

Shipping both is a deliberate product decision rather than belt-and-braces. A portfolio
project whose setup step can take an hour on a fresh machine is a project nobody runs, so
``make setup`` must work in minutes; and the OCR path has to be genuinely exercisable, not
skipped, or the scanned-document metrics mean nothing. Which engine actually ran is
recorded per page and reported in the evaluation, so the numbers are never ambiguous about
their source.

Both engines return ``(text, mean_word_confidence)`` with confidence normalised to 0..1.

``read_words`` is a second way in, used only to find what must be covered in a page image. It
is kept apart from ``ocr_image`` on purpose: that one produces the text the model sees, and a
change made for masking must never be able to change a measured result.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.ingest.ocr")

Engine = Literal["tesseract", "rapidocr", "none"]

# Insert a space at a lower-to-upper boundary, which is how RapidOCR renders a dropped
# space inside a mixed-case token. Conservative: all-caps runs are left alone because
# "INCOMETAXDEPARTMENT" cannot be re-split without a dictionary, and guessing there would
# corrupt correct output to cosmetically improve incorrect output.
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z])(?=[A-Z])")


@lru_cache(maxsize=1)
def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


@lru_cache(maxsize=1)
def rapidocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


@lru_cache(maxsize=1)
def select_engine(preferred: str = "auto") -> Engine:
    """Decide which engine to use, once, and say so in the log."""
    if preferred == "tesseract":
        return "tesseract" if tesseract_available() else "none"
    if preferred == "rapidocr":
        return "rapidocr" if rapidocr_available() else "none"

    if tesseract_available():
        log.info("OCR engine: tesseract")
        return "tesseract"
    if rapidocr_available():
        log.info(
            "OCR engine: RapidOCR (tesseract not installed). RapidOCR reads these "
            "documents accurately but drops some word spacing; install tesseract with "
            "`brew install tesseract` for the better engine."
        )
        return "rapidocr"
    log.warning(
        "no OCR engine available: image-only pages cannot be read. Install either "
        "`brew install tesseract` or `pip install rapidocr-onnxruntime`."
    )
    return "none"


@lru_cache(maxsize=1)
def _rapid_engine():
    from rapidocr_onnxruntime import RapidOCR

    log.info("loading RapidOCR models")
    return RapidOCR()


def _ocr_tesseract(image: Any, lang: str) -> tuple[str, float | None]:
    import pytesseract
    from pytesseract import Output

    data = pytesseract.image_to_data(image, lang=lang, output_type=Output.DICT)
    words, confidences = [], []
    for word, conf in zip(data.get("text", []), data.get("conf", [])):
        try:
            value = float(conf)
        except (TypeError, ValueError):
            continue
        # tesseract reports -1 for non-text regions, which carry no signal.
        if value < 0 or not str(word).strip():
            continue
        words.append(str(word))
        confidences.append(value)
    text = " ".join(words)
    mean = (sum(confidences) / len(confidences) / 100.0) if confidences else None
    return text, mean


def _ocr_rapid(image: Any) -> tuple[str, float | None]:
    import numpy as np

    engine = _rapid_engine()
    result, _ = engine(np.asarray(image))
    if not result:
        return "", None
    lines, confidences = [], []
    for item in result:
        # (box, text, confidence)
        text, conf = str(item[1]), item[2]
        lines.append(_CAMEL_BOUNDARY.sub(" ", text))
        try:
            confidences.append(float(conf))
        except (TypeError, ValueError):
            pass
    mean = (sum(confidences) / len(confidences)) if confidences else None
    return "\n".join(lines), mean


def ocr_image(
    image: Any, lang: str = "eng", preferred: str = "auto"
) -> tuple[str, float | None, Engine]:
    """OCR one PIL image. Returns ``(text, mean_confidence_0_to_1, engine_used)``."""
    engine = select_engine(preferred)
    if engine == "tesseract":
        text, conf = _ocr_tesseract(image, lang)
        return text, conf, engine
    if engine == "rapidocr":
        text, conf = _ocr_rapid(image)
        return text, conf, engine
    return "", None, "none"


@dataclass(frozen=True)
class Word:
    """One recognised word and where it is, in image pixels."""

    text: str
    confidence: float                       # 0..1
    box: tuple[int, int, int, int]          # left, top, right, bottom
    line: tuple[int, ...] | None = None     # which printed line it is on, where that is known


def read_words(image: Any) -> list[Word]:
    """Read ``image`` into words with positions, in reading order.

    Raises when no engine is available. An empty list has to mean that nothing is written
    there, because the caller treats a page with nothing on it as safe to show.
    """
    engine = select_engine()
    if engine == "tesseract":
        return _words_tesseract(image)
    if engine == "rapidocr":
        return _words_rapid(image)
    raise RuntimeError("no OCR engine is available, so the page cannot be checked")


def _words_tesseract(image: Any) -> list[Word]:
    """Run tesseract through pipes, so an unmasked page never becomes a temporary file.

    One thread per process: the caller already reads several angles at once.
    """
    from clauseiq.config import load_config

    cfg = load_config()
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    done = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", str(cfg.get("ingest.ocr_lang")), "tsv"],
        input=buffer.getvalue(), capture_output=True, check=True,
        timeout=float(cfg.get("masking.ocr_timeout_s")),
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    words = []
    for line in done.stdout.decode("utf-8", "replace").splitlines()[1:]:
        columns = line.split("\t", 11)
        if len(columns) < 12 or float(columns[10]) < 0 or not columns[11].strip():
            continue
        x, y, w, h = (int(v) for v in columns[6:10])
        words.append(Word(
            columns[11].strip(), float(columns[10]) / 100, (x, y, x + w, y + h),
            tuple(int(v) for v in columns[2:5]),
        ))
    return words


def _words_rapid(image: Any) -> list[Word]:
    """RapidOCR reports whole lines, so each line comes back as one word."""
    import numpy as np

    result, _ = _rapid_engine()(np.asarray(image))
    words = []
    for box, text, confidence in result or []:
        xs, ys = [int(p[0]) for p in box], [int(p[1]) for p in box]
        words.append(Word(str(text), float(confidence), (min(xs), min(ys), max(xs), max(ys))))
    return words
