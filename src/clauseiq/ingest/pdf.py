"""PDF ingestion.

Strategy: read the text layer with pdfplumber. When a page yields less text than
``ingest.min_chars_for_text_layer``, treat it as a scan, rasterize it with PyMuPDF and
run tesseract. PyMuPDF rather than pdf2image so there is no poppler dependency.

**Where Aadhaar masking happens, and why here.** Page text is checksum-verified (Verhoeff)
while the full number is still present, then redacted *before* the text is returned. Every
downstream consumer, including the language model, sees only ``XXXX XXXX 1234``. The
model therefore cannot extract, echo, log or persist a full number, because it never
receives one. Page images go through ``ingest.masking`` before they are written, and the
copy kept of an upload is rebuilt from those images.

**The order matters.** OCR reads the untouched page first and the image is masked after, so
nothing about masking can change the text the model sees.

Per-page signals captured here also serve the roadmap: OCR confidence and the masked page
image feed tamper detection (item 7), and the detected script feeds vernacular support
(item 4). The original file is not kept, so its SHA-256 is recorded: it can prove whether a
file presented later is the one that was processed.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import (
    find_aadhaar, hide_scattered, mask_in_name, redact_aadhaar_in_text, safe_name,
)
from clauseiq.schemas import PageSignals
from clauseiq.ingest.masking import MaskedPage, mask_page, scattered_numbers
from clauseiq.ingest.ocr import Word, ocr_image, select_engine

log = get_logger("clauseiq.ingest")

# Unicode ranges for the scripts the vernacular roadmap item targets.
_SCRIPT_RANGES = (
    ("Devanagari", 0x0900, 0x097F),
    ("Bengali", 0x0980, 0x09FF),
    ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF),
    ("Oriya", 0x0B00, 0x0B7F),
    ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F),
    ("Kannada", 0x0C80, 0x0CFF),
    ("Malayalam", 0x0D00, 0x0D7F),
)


@dataclass
class IngestedPage:
    """One page: its (redacted) text plus the signals we captured reading it."""

    page_number: int
    text: str
    char_count: int
    used_ocr: bool
    ocr_confidence: float | None
    image_path: str | None
    script: str | None
    language: str | None
    ocr_engine: str | None = None
    image_status: str | None = None
    image_note: str | None = None


@dataclass
class IngestedDocument:
    doc_id: str
    source_path: str
    source_sha256: str | None = None
    pages: list[IngestedPage] = field(default_factory=list)
    # Verified on the raw text before masking, which is the only point at which the
    # full number is available. None when the document contains no Aadhaar.
    aadhaar_checksum_valid: bool | None = None
    aadhaar_found: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        """All pages concatenated, with page markers so the model can cite a page."""
        return "\n\n".join(
            f"=== PAGE {p.page_number} ===\n{p.text}" for p in self.pages
        )

    @property
    def used_ocr(self) -> bool:
        return any(p.used_ocr for p in self.pages)

    @property
    def mean_ocr_confidence(self) -> float:
        """Mean OCR confidence over OCR'd pages; 1.0 when no page needed OCR.

        A native text layer is treated as perfectly reliable, which is the right prior:
        it is the publisher's own characters, not a recognition guess.
        """
        scores = [p.ocr_confidence for p in self.pages if p.used_ocr and p.ocr_confidence is not None]
        return sum(scores) / len(scores) if scores else 1.0

    def page_signals(self) -> list[PageSignals]:
        return [
            PageSignals(
                page_number=p.page_number,
                char_count=p.char_count,
                used_ocr=p.used_ocr,
                ocr_confidence=p.ocr_confidence,
                image_path=p.image_path,
                script=p.script,
                language=p.language,
                ocr_engine=p.ocr_engine,
                image_status=p.image_status,
                image_note=p.image_note,
            )
            for p in self.pages
        ]


def detect_script(text: str) -> str | None:
    """Return the dominant non-Latin script in ``text``, or 'Latin'.

    Data capture for the vernacular-documents roadmap item. Counts characters per
    Unicode block and returns the most frequent one.
    """
    if not text.strip():
        return None
    counts: dict[str, int] = {}
    latin = 0
    for ch in text:
        cp = ord(ch)
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin += 1
            continue
        for name, lo, hi in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[name] = counts.get(name, 0) + 1
                break
    if counts and max(counts.values()) > latin * 0.1:
        return max(counts, key=lambda k: counts[k])
    return "Latin" if latin else None


def _verify_and_redact(raw_text: str) -> tuple[str, bool | None, bool]:
    """Checksum any Aadhaar in ``raw_text``, then redact it.

    Returns ``(redacted_text, checksum_valid, found)``. ``checksum_valid`` is None when no
    number is present, or when none of them can be judged: a Virtual ID, or a number with
    a misread digit. When several can be judged, all must pass.
    """
    matches = find_aadhaar(raw_text)
    if not matches:
        return raw_text, None, False
    verdicts = [m.valid for m in matches if m.valid is not None]
    valid = all(verdicts) if verdicts else None
    return redact_aadhaar_in_text(raw_text) or "", valid, True


def _render(page: Any, dpi: int, max_megapixels: float) -> Any:
    """Rasterize a page, at a lower resolution when it is very large.

    A page's size is whatever the file claims. One kilobyte of PDF can ask for a raster of
    several gigabytes, and converters that map one pixel to one point ask for a big one
    quite innocently.
    """
    from PIL import Image

    pixels = (page.rect.width * dpi / 72) * (page.rect.height * dpi / 72)
    if pixels > max_megapixels * 1e6:
        dpi = max(1, int(dpi * (max_megapixels * 1e6 / pixels) ** 0.5))
    pix = page.get_pixmap(dpi=dpi)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _own_words(page: Any, scale: float = 200 / 72) -> list[Word]:
    """The PDF's own words, at ``scale`` pixels to a point, before any rotation flag.

    In that frame the text of a rotated page is level, so words that follow one another can be
    told from words that do not.

    Words lying over a picture get no confidence. A scanner writes its own reading of a scan
    behind it, and that reading can be as wrong as any other. It is still searched for
    numbers, but it is not proof that what is printed there has been read.
    """
    import pymupdf

    pictures = [pymupdf.Rect(info["bbox"]) for info in page.get_image_info()]
    return [
        Word(
            text, 0.0 if any(pymupdf.Rect(box).intersects(p) for p in pictures) else 1.0,
            tuple(round(v * scale) for v in box), (block, line),
        )
        for *box, text, block, line, _ in page.get_text("words")
    ]


def _mask(page: Any, image: Any) -> MaskedPage:
    """Mask a rendered page, using the positions of the PDF's own words where it has any."""
    words = _own_words(page, image.width / page.rect.width)
    # A page with no pictures and no annotations is drawn entirely from words we can see.
    plain = bool(words) and not page.get_image_info() and page.first_annot is None
    return mask_page(
        image, layer_words=words, rotation=page.rotation, has_picture=not plain
    )


def _write_pdf(path: Path, pages: list[tuple[bytes, float, float]]) -> None:
    """Build a PDF that holds the masked page images and nothing else.

    Redacting the original in place would leave its attachments, comments, form fields and
    metadata behind, any of which can hold the number.
    """
    import pymupdf

    out = pymupdf.open()
    for jpeg, width, height in pages:
        page = out.new_page(width=width, height=height)
        page.insert_image(page.rect, stream=jpeg)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(str(path), garbage=3, deflate=True)
    out.close()


def ingest_pdf(
    path: str | Path, doc_id: str | None = None, *, save_images: bool = True,
    content: bytes | None = None, masked_copy: bool = False,
) -> IngestedDocument:
    """Ingest one PDF into redacted per-page text plus signals.

    With ``content`` the bytes are used as given and ``path`` is only where the file belongs.
    With ``masked_copy`` a masked version is written to ``path``, which is how an upload is
    kept without its original ever being saved.
    """
    import pdfplumber
    import pymupdf

    cfg = load_config()
    min_chars = int(cfg.get("ingest.min_chars_for_text_layer"))
    dpi = int(cfg.get("ingest.raster_dpi"))
    max_megapixels = float(cfg.get("ingest.max_page_megapixels"))
    ocr_lang = str(cfg.get("ingest.ocr_lang"))
    want_script = bool(cfg.get("ingest.detect_script", True))

    pdf_path = Path(path)
    # The file name becomes a folder name, a database key and a log line, so it is an
    # output like any other. People do name scans after the number printed on them.
    doc = IngestedDocument(
        doc_id=mask_in_name(doc_id or pdf_path.stem),
        source_path=mask_in_name(str(pdf_path)),
    )
    if content is None:
        if not pdf_path.exists():
            doc.errors.append(f"file not found: {doc.source_path}")
            return doc
        content = pdf_path.read_bytes()
    doc.source_sha256 = hashlib.sha256(content).hexdigest()
    doc.doc_id = safe_name(doc_id or pdf_path.stem, content)

    pages_dir = cfg.path_for("pages") / doc.doc_id
    if save_images:
        pages_dir.mkdir(parents=True, exist_ok=True)

    # Pass 1: the text layer.
    layer_text: dict[int, str] = {}
    try:
        with pdfplumber.open(io.BytesIO(content)) as pl:
            for i, page in enumerate(pl.pages, start=1):
                layer_text[i] = page.extract_text() or ""
    except Exception as exc:
        doc.errors.append(mask_in_name(f"pdfplumber failed: {type(exc).__name__}: {exc}"))

    # Pass 2: rasterize, and OCR wherever the text layer was too thin.
    checksum_results: list[bool] = []
    try:
        mu = pymupdf.open(stream=content, filetype="pdf")
    except Exception as exc:
        doc.errors.append(mask_in_name(f"pymupdf failed to open: {type(exc).__name__}: {exc}"))
        return doc
    if mu.needs_pass:
        doc.errors.append("the PDF is password-protected, so nothing in it could be read")
        mu.close()
        return doc

    copies: list[tuple[bytes, float, float]] = []
    try:
        for i, mu_page in enumerate(mu, start=1):
            # pdfplumber ignores a page's rotation flag: it returns one word per line, or
            # each word reversed, which would leave the wrong four digits showing.
            raw = mu_page.get_text() if mu_page.rotation else layer_text.get(i, "")
            needs_ocr = len(raw.strip()) < min_chars
            used_ocr = False
            ocr_conf: float | None = None
            image_path: str | None = None
            engine_used: str | None = None

            pil_image = None
            if save_images or masked_copy or needs_ocr:
                pil_image = _render(mu_page, dpi, max_megapixels)

            if needs_ocr:
                if select_engine() == "none":
                    doc.errors.append(
                        f"page {i} has no text layer and no OCR engine is available; "
                        "page text is empty. Install `brew install tesseract` or "
                        "`pip install rapidocr-onnxruntime`."
                    )
                else:
                    try:
                        raw, ocr_conf, engine_used = ocr_image(pil_image, ocr_lang)
                        used_ocr = True
                    except Exception as exc:
                        doc.errors.append(
                            f"OCR failed on page {i}: {type(exc).__name__}: {exc}"
                        )

            # Every page image is kept, because the review console shows it beside the
            # extracted fields. Masked first, and only now that OCR has read the original.
            masked: MaskedPage | None = None
            if save_images or masked_copy:
                masked = _mask(mu_page, pil_image)
                buffer = io.BytesIO()
                masked.image.save(buffer, format="JPEG", quality=85, optimize=True)
                copies.append((buffer.getvalue(), mu_page.rect.width, mu_page.rect.height))
                if save_images:
                    out = pages_dir / f"page_{i:03d}.jpg"
                    out.write_bytes(buffer.getvalue())
                    image_path = str(out.relative_to(cfg.path_for("pages").parent.parent))

            # A number that wraps inside a table cell is in pieces in the text. Only its
            # position on the page shows that they belong together, and only the checksum
            # confirms it, so there is nothing left to verify.
            for parts in masked.scattered if masked else scattered_numbers(_own_words(mu_page)):
                raw = hide_scattered(raw, parts)
                doc.aadhaar_found = True
                checksum_results.append(True)

            # Checksum, then redact. The full number goes no further than this line.
            redacted, valid, found = _verify_and_redact(raw)
            if found:
                doc.aadhaar_found = True
                if valid is not None:
                    checksum_results.append(valid)

            doc.pages.append(
                IngestedPage(
                    page_number=i,
                    text=redacted,
                    char_count=len(redacted),
                    used_ocr=used_ocr,
                    ocr_confidence=ocr_conf,
                    image_path=image_path,
                    script=detect_script(redacted) if want_script else None,
                    language="en" if want_script else None,
                    ocr_engine=engine_used,
                    image_status=masked.status if masked else None,
                    image_note=masked.reason if masked else None,
                )
            )
    finally:
        mu.close()
    if masked_copy and copies:
        _write_pdf(pdf_path, copies)

    if checksum_results:
        doc.aadhaar_checksum_valid = all(checksum_results)

    log.debug(
        "ingested %s: %d page(s), ocr=%s, chars=%d",
        doc.doc_id, len(doc.pages), doc.used_ocr,
        sum(p.char_count for p in doc.pages),
    )
    return doc
