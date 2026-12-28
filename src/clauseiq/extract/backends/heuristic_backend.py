"""Deterministic, model-free extraction backend.

Two jobs:

1. **Keep the demo runnable** with no model loaded, so the Streamlit console and the test
   suite work on a machine with no Ollama.
2. **Serve as an honest baseline.** These documents are templated, so a parser that finds
   ``Label : value`` lines does genuinely well on clean text. Comparing the model against
   it answers the question a product manager should ask before shipping inference at all:
   *does the model earn its latency?* The interesting part of that comparison is where the
   baseline collapses, which is OCR'd scans with garbled labels and multi-page documents
   where the label and value are separated.

It reads only the document text it is given. It never looks at ground-truth labels, so it
cannot flatter itself, and its numbers mean exactly what they appear to mean.
"""

from __future__ import annotations

import re
import time
from typing import Any

from clauseiq.extract.backends.base import LLMResponse
from clauseiq.privacy import MASK_PREFIX
from clauseiq.validate.rules import IFSC_RE, PAN_RE

# Printed labels as they appear in these document templates. Order matters: the first
# alias that matches wins, so the more specific label goes first.
FIELD_LABELS: dict[str, tuple[str, ...]] = {
    "full_name": ("Consumer Name", "Name of Insured", "Name"),
    "father_name": ("Father's Name", "Fathers Name"),
    "date_of_birth": ("Date of Birth",),
    "gender": ("Gender", "Sex"),
    "pan_number": ("Permanent Account Number", "PAN"),
    "aadhaar_number": (),            # found by its masked shape, not by a label
    "address": ("Service Address", "Address"),
    "passport_number": ("Passport No.", "Passport Number"),
    "date_of_issue": ("Date of Issue",),
    "date_of_expiry": ("Date of Expiry",),
    "place_of_issue": ("Place of Issue",),
    "bill_date": ("Bill Date",),
    "service_provider": (),           # the letterhead, handled specially
    "consumer_number": ("Consumer Number", "Consumer No"),
    "borrower_name": ("Borrower Name",),
    "co_applicant_name": ("Co-Applicant Name", "Co Applicant Name"),
    "loan_account_number": ("Loan Account Number",),
    "principal_amount": ("Sanctioned Principal",),
    "annual_interest_rate": ("Rate of Interest",),
    "tenure_months": ("Tenure",),
    "emi_amount": ("Equated Monthly Instalment", "EMI"),
    "sanction_date": ("Date of Sanction",),
    "bank_name": ("Bank Name",),
    "ifsc_code": ("IFSC Code", "IFSC"),
    "insured_name": ("Name of Insured",),
    "policy_number": ("Policy Number", "Policy No"),
    "claim_number": ("Claim Number", "Claim No"),
    "claim_amount": ("Amount Claimed",),
    "sum_insured": ("Sum Insured",),
    "incident_date": ("Date of Incident",),
    "claim_date": ("Date of Claim Intimation",),
    "nominee_name": ("Nominee",),
    "hospital_or_garage": ("Treating Hospital", "Repairing Garage"),
}

# Values the templates print to mean "nothing here".
_NULL_VALUES = {"not applicable", "not declared", "not available", "n/a", "-", ""}

_PAGE_MARKER = re.compile(r"^=== PAGE (\d+) ===$", re.MULTILINE)
_MASKED_ID = re.compile(re.escape(MASK_PREFIX.strip()) + r"\s*(\d{4})")
_DOC_TEXT = re.compile(
    r"--- BEGIN DOCUMENT TEXT[^\n]*---\n(.*?)\n--- END DOCUMENT TEXT", re.DOTALL
)


def _split_pages(text: str) -> list[tuple[int, str]]:
    """Split page-marked text into ``(page_number, page_text)``."""
    markers = list(_PAGE_MARKER.finditer(text))
    if not markers:
        return [(1, text)]
    pages: list[tuple[int, str]] = []
    for i, m in enumerate(markers):
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        pages.append((int(m.group(1)), text[start:end]))
    return pages


def _clean(value: str) -> str | None:
    v = re.sub(r"\s+", " ", value).strip().strip(":").strip()
    return None if v.lower() in _NULL_VALUES else (v or None)


def _find_labelled(pages: list[tuple[int, str]], aliases: tuple[str, ...]):
    """Find the first ``alias : value`` hit. Returns ``(value, page, span)``."""
    for alias in aliases:
        pattern = re.compile(
            r"(?:^|\n)\s*(?:[A-Z ]*?)?" + re.escape(alias) + r"\s*:\s*([^\n]+)",
            re.IGNORECASE,
        )
        for page_no, page_text in pages:
            m = pattern.search(page_text)
            if m:
                value = _clean(m.group(1))
                if value is not None:
                    span = re.sub(r"\s+", " ", m.group(0)).strip()[:80]
                    return value, page_no, span
    return None, None, None


def _find_pattern(pages: list[tuple[int, str]], pattern: re.Pattern[str]):
    for page_no, page_text in pages:
        for token in re.split(r"[\s,]+", page_text):
            if pattern.fullmatch(token.strip()):
                return token.strip(), page_no, token.strip()
        m = pattern.search(page_text)
        if m:
            return m.group(0), page_no, m.group(0)
    return None, None, None


def _find_block(pages: list[tuple[int, str]], headings: tuple[str, ...]):
    """Find a bare ``Heading`` line and return the lines beneath it as one value."""
    for heading in headings:
        pattern = re.compile(r"(?:^|\n)\s*" + re.escape(heading) + r"\s*\n", re.IGNORECASE)
        for page_no, page_text in pages:
            m = pattern.search(page_text)
            if not m:
                continue
            collected: list[str] = []
            for line in page_text[m.end():].splitlines():
                stripped = line.strip()
                # Stop at a blank line, a new "Label :" row, or a sentence of prose.
                if not stripped or ":" in stripped:
                    break
                if len(collected) >= 3 or stripped.endswith("."):
                    break
                collected.append(stripped)
            if collected:
                value = _clean(" ".join(collected))
                if value:
                    return value, page_no, value[:80]
    return None, None, None


class HeuristicBackend:
    """Label-matching extractor. No model, fully deterministic."""

    name = "heuristic"
    model = "heuristic-labels-v1"

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, system: str | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        started = time.perf_counter()

        body = _DOC_TEXT.search(prompt)
        document_text = body.group(1) if body else prompt
        pages = _split_pages(document_text)
        first_page_text = pages[0][1] if pages else ""

        fields = list((schema.get("properties") or {}).keys())
        out: dict[str, Any] = {}

        for name in fields:
            value: str | None = None
            page: int | None = None
            span: str | None = None
            confidence = 0.0

            aliases = FIELD_LABELS.get(name, ())
            if aliases:
                value, page, span = _find_labelled(pages, aliases)
                if value is not None:
                    confidence = 0.80

            if value is None and name == "aadhaar_number":
                m = _MASKED_ID.search(document_text)
                if m:
                    value, span, confidence = m.group(0), m.group(0), 0.85
                    page = next(
                        (p for p, t in pages if m.group(0) in t), 1
                    )

            if value is None and name == "address":
                # Some templates print "Address" as a bare heading with the value on the
                # following lines rather than after a colon. A fair baseline handles that:
                # strawmanning the baseline would make the model comparison meaningless.
                value, page, span = _find_block(pages, ("Address",))
                if value is not None:
                    confidence = 0.65

            if value is None and name == "service_provider":
                # The utility's name is the letterhead: the first substantial line.
                for line in first_page_text.splitlines():
                    candidate = line.strip()
                    if len(candidate) > 12 and not candidate.endswith(":"):
                        value, page, span, confidence = candidate, 1, candidate[:80], 0.45
                        break

            if value is None and name in ("pan_number", "ifsc_code"):
                pattern = PAN_RE if name == "pan_number" else IFSC_RE
                bare = re.compile(pattern.pattern.strip("^$"))
                value, page, span = _find_pattern(pages, bare)
                if value is not None:
                    # Found by shape alone, with no label to confirm it belongs to this
                    # field. Genuinely weaker evidence, so a genuinely lower confidence.
                    confidence = 0.40

            out[name] = {
                "value": value,
                "source_page": page or 1,
                "source_span": span or "",
                "confidence": round(confidence, 3),
            }

        return LLMResponse(
            text="", parsed=out, prompt_tokens=0, completion_tokens=0,
            latency_s=time.perf_counter() - started,
            model=self.model, backend=self.name,
            meta={"deterministic": True},
        )

    def generate_text(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
        cache_key_extra: str = "",
    ) -> LLMResponse:
        """No model, so no reasoning.

        For compliance questions this returns the insufficient-evidence sentinel rather
        than an invented answer. That is the correct behaviour for a baseline that cannot
        read: it keeps the console usable and reports honestly that it has nothing.
        """
        started = time.perf_counter()
        return LLMResponse(
            text=(
                "INSUFFICIENT_EVIDENCE\n"
                "The heuristic backend performs no reasoning over retrieved text. "
                "Set llm.backend to ollama in config.yaml to answer compliance questions."
            ),
            latency_s=time.perf_counter() - started,
            model=self.model, backend=self.name, meta={"deterministic": True},
        )
