"""Build everything the public website shows, from recorded results.

    .venv/bin/python website/scripts/build_data.py

Reads only the files listed in ``website/publish.json`` and writes ``website/content/``. Values
are hidden *before* anything is written, so a full number never reaches a file the website is
built from. In images they are painted over in the pixels and saved flat, with no text layer.

The original PDFs are read here, on the author's machine, to redraw the pages and to look up
where a quoted line is printed. They are never copied.
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pymupdf
import yaml
from PIL import Image, ImageDraw, ImageFont

SITE = Path(__file__).resolve().parents[1]
ROOT = SITE.parent
sys.path.insert(0, str(ROOT / "src"))

from clauseiq.evaluation.matching import values_match  # noqa: E402
from clauseiq.ingest.ocr import read_words  # noqa: E402
from clauseiq.rag.corpus import load_chunks  # noqa: E402

PUBLISH = json.loads((SITE / "publish.json").read_text())
CONTENT = SITE / "content"
WIDTH, MEDIUM, SMALL = 1400, 800, 240      # page image widths, in pixels
DOT = "•"

FIELD_LABELS = {
    "borrower_name": "Borrower", "co_applicant_name": "Co-applicant",
    "loan_account_number": "Loan account", "principal_amount": "Loan amount",
    "annual_interest_rate": "Interest rate", "tenure_months": "Term, months",
    "emi_amount": "Monthly instalment", "sanction_date": "Date approved", "bank_name": "Bank",
    "ifsc_code": "IFSC code", "insured_name": "Insured person", "policy_number": "Policy number",
    "claim_number": "Claim number", "claim_amount": "Amount claimed", "sum_insured": "Sum insured",
    "incident_date": "Date of incident", "claim_date": "Date of claim", "nominee_name": "Nominee",
    "hospital_or_garage": "Hospital or garage", "full_name": "Name", "date_of_birth": "Date of birth",
    "gender": "Gender", "aadhaar_number": "Identity number", "address": "Address",
    "father_name": "Father’s name", "pan_number": "Tax number", "passport_number": "Travel form number",
    "date_of_issue": "Date of issue", "date_of_expiry": "Date of expiry",
    "place_of_issue": "Place of issue", "bill_date": "Bill date", "service_provider": "Supplier",
    "consumer_number": "Consumer number",
}
KINDS = {"loan_agreement": "Loan", "insurance_claim": "Claim", "kyc_aadhaar": "Identity",
         "kyc_pan": "Identity", "kyc_passport": "Identity", "kyc_address_proof": "Address proof"}


# ---------------------------------------------------------------------------
# Hiding values. One rule per kind, used for the text and for the image.
# ---------------------------------------------------------------------------

def keep_last(value: str, shown: int) -> str:
    """Dots for every character but the last ``shown``. Spaces stay, so the shape is readable."""
    cut = len(value) - shown
    return "".join(ch if i >= cut or ch == " " else DOT for i, ch in enumerate(value))


def year_only(value: str) -> str:
    return re.sub(r"\d\d/\d\d/", f"{DOT}{DOT}/{DOT}{DOT}/", value)


def hide_address(value: str) -> str:
    """Hide the house number at the start and the six-digit PIN code at the end."""
    value = re.sub(r"^\S*\d\S*(?=,)", DOT * 2, value)
    return re.sub(r"\d{6}\b", DOT * 6, value)


COVERED = "Name covered"
SUMMARIES = 15       # files in data/reference; a test counts them
# What is printed beside a label on the page, and how it is hidden there.
PAGE_RULES = {
    "Permanent Account Number": lambda v: keep_last(v, 4),
    "Loan Account Number": lambda v: keep_last(v, 4), "Account Number": lambda v: keep_last(v, 4),
    "Claim Number": lambda v: keep_last(v, 4), "Policy Number": lambda v: keep_last(v, 4),
    "Consumer Number": lambda v: keep_last(v, 4), "Passport No.": lambda v: keep_last(v, 2),
    "Contact Number": lambda v: DOT * len(v), "IFSC Code": lambda v: DOT * len(v),
    "Customer ID": lambda v: DOT * len(v), "Date of Birth": year_only,
    "Bank Name": lambda v: COVERED, "Treating Hospital": lambda v: COVERED,
    "Repairing Garage": lambda v: COVERED,
}
# The same rules for the extracted fields.
FIELD_RULES = {
    "loan_account_number": lambda v: keep_last(v, 4), "policy_number": lambda v: keep_last(v, 4),
    "claim_number": lambda v: keep_last(v, 4), "consumer_number": lambda v: keep_last(v, 4),
    "pan_number": lambda v: keep_last(v, 4), "aadhaar_number": lambda v: keep_last(v, 4),
    "passport_number": lambda v: keep_last(v, 2), "ifsc_code": lambda v: DOT * len(v),
    "date_of_birth": year_only, "address": hide_address, "bank_name": lambda v: COVERED,
    "service_provider": lambda v: COVERED, "hospital_or_garage": lambda v: COVERED,
}
# Headings and small print that would make a sample look like a real identity document. None
# leaves the place empty.
NEUTRAL: dict[str, str | None] = {
    "Government of India": "SAMPLE IDENTITY FORM", "PHOTO": "NO PHOTO",
    "Unique Identification Authority of India": "Made-up document for testing",
    "Aadhaar - Aam Aadmi ka Adhikar": None,
    "Aadhaar is proof of identity, not of citizenship.": None,
    "INCOME TAX DEPARTMENT": "SAMPLE TAX FORM", "GOVT. OF INDIA": "Made-up document for testing",
    "Permanent Account Number Card": "Tax number", "This card is issued under": None,
    "the purposes of customer identification under": None,
    "REPUBLIC OF INDIA": "SAMPLE TRAVEL FORM", "PASSPORT": "Made-up document for testing",
    "Passport No.": "Form number", "Holder's signature and address": None,
    "identification under the Reserve Bank": None,
}


# ---------------------------------------------------------------------------
# Page images
# ---------------------------------------------------------------------------

Word = tuple[float, float, float, float, str]


def face(size: float, bold: bool) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(io.BytesIO(pymupdf.Font("hebo" if bold else "helv").buffer), size)


def rows_of(words: list[Word]) -> list[list[Word]]:
    """Group words into printed rows, left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        middle = (w[1] + w[3]) / 2
        if rows and abs((rows[-1][0][1] + rows[-1][0][3]) / 2 - middle) < (w[3] - w[1]) * .6:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(row, key=lambda w: w[0]) for row in rows]


class Page:
    """One page being redrawn: what is printed where, and the picture being painted."""

    def __init__(self, page: pymupdf.Page) -> None:
        scale = WIDTH / page.rect.width
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
        self.image = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
        self.draw = ImageDraw.Draw(self.image)
        self.scanned = not page.get_text("words")
        if self.scanned:
            self.words = [(*w.box, w.text) for w in read_words(self.image)]
        else:
            self.words = [tuple(v * scale for v in w[:4]) + (w[4],) for w in page.get_text("words")]
        self.rows = rows_of(self.words)

    def replace(self, words: list[Word], text: str | None, *, bold: bool = True,
                shaded: bool = True, centred: bool = False) -> None:
        """Paint over ``words`` and write ``text`` in their place."""
        x0, y0 = min(w[0] for w in words), min(w[1] for w in words)
        x1, y1 = max(w[2] for w in words), max(w[3] for w in words)
        height = y1 - y0
        # The lightest common shade around the words is the paper. One pixel could be ink.
        around = self.image.crop((int(x0) - 20, int(y0) - 6, int(x1) + 20, int(y1) + 6))
        shades = sorted(around.getdata(), key=sum)
        paper = shades[int(len(shades) * .8)]
        self.draw.rectangle((x0 - 4, y0 - 3, x1 + 4, y1 + 3), fill=paper)
        if text is None:
            return
        font = face(height * (.98 if self.scanned else .72), bold)
        length = self.draw.textlength(text, font=font)
        room = x1 - x0 - 2
        if text == COVERED and length > room:       # inside a sentence, so it must not spill over
            font = face(font.size * room / length, bold)
            length = self.draw.textlength(text, font=font)
        left = (x0 + x1 - length) / 2 if centred else x0
        if shaded:
            self.draw.rectangle((left - 6, y0 - 2, left + length + 6, y1 + 2), fill=(228, 228, 224))
            if not centred and left + length + 6 < x1 + 4:
                self.draw.rectangle((left - 6, y0 - 2, x1 + 4, y1 + 2), fill=(228, 228, 224))
        self.draw.text((left, (y0 + y1) / 2), text, font=font, fill=(35, 40, 46), anchor="lm")

    def hide_values(self) -> None:
        """Every labelled value, and every loose number, that has a rule."""
        for row in self.rows:
            text = [w[4] for w in row]
            colon = next((i for i, t in enumerate(text) if t == ":"), None)
            if colon is not None and row[colon + 1:]:
                label, value = " ".join(text[:colon]), row[colon + 1:]
                rule = PAGE_RULES.get(label)
                if rule:
                    self.replace(value, rule(" ".join(w[4] for w in value)))
                continue
            line = " ".join(text)
            if re.fullmatch(r"(\d{4} ){2}\d{4}|[A-Z]{5}\d{4}[A-Z]", line):
                self.replace(row, keep_last(line, 4))
            elif re.search(r" - \d{6}$", line):
                self.replace(row, hide_address(line), bold=False)
            else:       # an identity number beside something else on its row, such as a photo box
                for i in range(len(row) - 2):
                    if all(re.fullmatch(r"\d{4}", t) for t in text[i:i + 3]):
                        self.replace(row[i:i + 3], keep_last(" ".join(text[i:i + 3]), 4))

    def cover_names(self, names: list[str]) -> None:
        """Cover every mention of an organisation, whatever its capitals or punctuation."""
        plain = lambda t: re.sub(r"\W", "", t).lower()  # noqa: E731
        for name in names:
            want = [plain(t) for t in name.split()]
            for row in self.rows:
                for i in range(len(row) - len(want) + 1):
                    if [plain(w[4]) for w in row[i:i + len(want)]] == want:
                        heading = len(row) == len(want) and row[0][0] > WIDTH * .25
                        self.replace(row[i:i + len(want)], "COMPANY NAME COVERED" if heading else "Name covered",
                                     bold=heading, centred=heading)

    def neutralise(self) -> None:
        """Replace the headings and small print of an identity document."""
        for start, text in NEUTRAL.items():
            want = start.split()
            for row in self.rows:
                got = [w[4] for w in row]
                for i in range(len(got) - len(want) + 1):
                    if got[i:i + len(want)] != want:
                        continue
                    whole = row[i:] if text is None else row[i:i + len(want)]
                    if start == "PHOTO":
                        self.replace(whole, text, bold=False, shaded=False, centred=True)
                    else:
                        self.replace(whole, text, bold=text is not None and text.isupper(),
                                     shaded=False, centred=whole[0][0] > WIDTH * .25)

    def mark(self) -> None:
        """Write SYNTHETIC across the page, twice, so no crop of the page loses it."""
        stamp = Image.new("RGBA", (1500, 260), (0, 0, 0, 0))
        ImageDraw.Draw(stamp).text((750, 130), "SYNTHETIC", font=face(212, True),
                                   fill=(20, 32, 44, 30), anchor="mm")
        stamp = stamp.rotate(24, expand=True, resample=Image.BICUBIC)
        for middle in (.30, .80):
            at = ((WIDTH - stamp.width) // 2, int(self.image.height * middle - stamp.height / 2))
            self.image.paste(stamp, at, stamp)

    def save(self, name: str, width: int = WIDTH, quality: int = 80) -> None:
        image = self.image
        if width != WIDTH:
            image = image.resize((width, round(image.height * width / WIDTH)), Image.LANCZOS)
        image.save(CONTENT / "pages" / f"{name}.webp", "WEBP", quality=quality, method=6)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

def find_line(page: pymupdf.Page, quoted: str) -> list[float] | None:
    """Where the quoted line is printed, in percent of the page. None unless it is there once.

    Every word has to match, in order. A near match would be a guess.
    """
    want = [t for t in quoted.split() if t != ":"]
    words = [w for w in page.get_text("words") if w[4] != ":"]
    hits = [words[i:i + len(want)] for i in range(len(words) - len(want) + 1)
            if [w[4] for w in words[i:i + len(want)]] == want]
    if not want or len(hits) != 1:
        return None
    x0, y0 = min(w[0] for w in hits[0]), min(w[1] for w in hits[0])
    x1, y1 = max(w[2] for w in hits[0]), max(w[3] for w in hits[0])
    wide, high = page.rect.width, page.rect.height
    return [round(v, 2) for v in (x0 / wide * 100, y0 / high * 100,
                                  (x1 - x0) / wide * 100, (y1 - y0) / high * 100)]


def why(doc_id: str, record: dict[str, Any], label: dict[str, Any]) -> str:
    """The recorded reason, in plain words. Every figure comes from the record."""
    value = {f["name"]: f["value"] for f in record["fields"]}
    said = " ".join(record["review_reasons"])
    if doc_id == "loan_agreement_001":
        expected = float(re.search(r"expected ~([\d,.]+)", said)[1].replace(",", ""))
        return (f"The monthly instalment does not add up. The form says Rs. {value['emi_amount']}. At "
                f"that loan amount, rate and term it should be about Rs. {expected:,.0f}.")
    if doc_id == "loan_agreement_005":
        assert "5th char must be 0" in said and value["ifsc_code"][4] == "O"
        return ("The IFSC code broke its format rule. Its fifth character must be a zero, but the "
                "scan was read as the letter O.")
    if doc_id in ("loan_agreement_009", "insurance_claim_001"):
        name = "co_applicant_name" if doc_id.startswith("loan") else "nominee_name"
        box = "co-applicant" if doc_id.startswith("loan") else "nominee"
        assert label["fields"][name] is None
        return (f"No rule failed, so nobody looked. But the {box} box says “{value[name]}”, and that "
                "was stored as a person’s name. It should have been left blank.")
    if doc_id == "insurance_claim_007":
        return (f"The claim is dated {value['claim_date']}, before the incident on "
                f"{value['incident_date']}.")
    if doc_id == "insurance_claim_015":
        assert value["policy_number"] is None
        return "The policy number is missing from the form, and a claim needs one."
    if doc_id == "kyc_aadhaar_001":
        assert record["aadhaar_checksum_valid"] is False
        return "The identity number fails its checksum, so it cannot be a properly formed number."
    if doc_id == "kyc_pan_008":
        on_file = re.search(r"reference '([^']+)'", said)[1]
        return f"The name on the form, {value['full_name']}, does not match the name on file, {on_file}."
    if doc_id == "kyc_passport_004":
        return (f"No rule failed, so nobody looked. But the name was stored as “{value['full_name']}”, "
                f"and it is {label['fields']['full_name']}. The name check ignores word order.")
    if doc_id == "kyc_address_proof_002":
        age, limit = re.search(r"is (\d+) days old, beyond the (\d+) day", said).groups()
        return f"The bill was {age} days old. As proof of address it may be at most {limit} days old."
    assert not said
    return "Every rule passed, and every field was read correctly."


def check_words(field: dict[str, Any]) -> str:
    """What the recorded check found, in a few words."""
    status, said = field["validation_status"], field["validation_message"] or ""
    if status == "not_applicable":
        return "No name on file to compare" if "reference name" in said else "No rule for this field"
    if status == "fail":
        for sign, text in (("reconcile", "Does not add up"), ("5th char", "Wrong format"),
                           ("before the incident", "Before the incident"), ("missing", "Missing"),
                           ("does not match reference", "Not the name on file"), ("days old", "Too old")):
            if sign in said:
                return text
        raise ValueError(f"no wording for this failed check: {field['name']}")
    if "matches reference" in said:
        return "Matches the name on file"
    return "Adds up" if "reconciles" in said else "Passed"


def build_document(entry: dict[str, str]) -> dict[str, Any]:
    doc_id, slug = entry["id"], entry["slug"]
    record = json.loads((ROOT / f"data/demo/extractions/{doc_id}.json").read_text())
    label = json.loads((ROOT / f"data/labels/{doc_id}.json").read_text())
    pdf = pymupdf.open(ROOT / f"data/raw/{doc_id}.pdf")
    by_name = {f["name"]: f for f in record["fields"]}
    names = [label["fields"][n] for n in ("bank_name", "service_provider", "hospital_or_garage")
             if label["fields"].get(n)]

    pages = [Page(page) for page in pdf]
    if record["doc_type"] == "insurance_claim":
        names.append(" ".join(w[4] for w in pages[0].rows[0]))      # the insurer heads the page
        names += [" ".join(w[4] for w in row[i + 1:]) for row in pages[0].rows
                  for i, w in enumerate(row) if w[4] == ":" and row[0][4] == "Bank"]
    for number, page in enumerate(pages, 1):
        page.hide_values()
        page.cover_names(names)
        if KINDS[record["doc_type"]] == "Identity":
            page.neutralise()
        page.mark()
        page.save(f"{slug}-{number}")
    pages[0].save(f"{slug}-1-small", SMALL, 70)
    if slug == "loan-1":
        pages[0].save(f"{slug}-1-medium", MEDIUM, 74)

    fields = []
    for name, f in by_name.items():
        got, want = f["value"], label["fields"].get(name)
        shown = "" if got is None else FIELD_RULES.get(name, str)(str(got))
        if name == "ifsc_code" and "5th char" in (f["validation_message"] or ""):
            shown = DOT * 4 + got[4] + DOT * 6      # the misread character is the whole point
        if f["kind"] == "amount" and shown:
            shown = f"Rs. {shown}"
        right = values_match(f["kind"], got, want).matched
        number = f["source_page"] or 1
        box = None if pages[number - 1].scanned or not f["source_span"] else \
            find_line(pdf[number - 1], f["source_span"])
        fields.append({
            "name": name, "label": FIELD_LABELS[name], "value": shown, "page": number, "box": box,
            "confidence": round(f["confidence"], 2), "status": f["validation_status"],
            "check": check_words(f), "correct": right,
            "should_be": None if right or name == "ifsc_code" else (want or "left blank"),
        })
    outcome = "review" if record["requires_review"] else \
        "approved" if all(f["correct"] for f in fields) else "approved_wrong"
    return {
        "slug": slug, "title": entry["title"], "kind": KINDS[record["doc_type"]], "outcome": outcome,
        "why": why(doc_id, record, label), "planted": bool(label["defects"]),
        "confidence": round(record["document_confidence"], 2), "scanned": pages[0].scanned,
        "pages": len(pages), "ratio": round(pages[0].image.height / WIDTH, 4), "fields": fields,
    }


# ---------------------------------------------------------------------------
# Questions and results
# ---------------------------------------------------------------------------

def paragraphs_of(text: str) -> list[str]:
    """The paragraphs of an excerpt, without its heading."""
    body = re.sub(r"^#+ .*\n+", "", text, flags=re.M)
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", body) if p.strip()]


def build_summaries() -> list[dict[str, Any]]:
    """All 15 summaries, split as they were for the recorded answers. The live search uses them."""
    chunks = load_chunks(ROOT / "data/reference")
    listed = {Path(p).stem for p in PUBLISH["read"]["summaries"]}
    assert {c.doc_id for c in chunks} == listed, "a summary is not on the list in publish.json"
    return [{"id": c.chunk_id, "title": c.title, "topic": c.regulator, "text": paragraphs_of(c.text)}
            for c in chunks]


def build_questions() -> dict[str, Any]:
    """The recorded answers. Excerpts are stored once each, because questions share them."""
    pack = json.loads((ROOT / "data/demo/qa_pack.json").read_text())
    excerpts, questions = {}, []
    for q in pack.values():
        for e in q["evidence"]:
            excerpts[e["chunk_id"]] = {
                "title": e["title"], "topic": e["regulator"], "text": paragraphs_of(e["text"])}
        refused = q["answer"].startswith("INSUFFICIENT_EVIDENCE")
        questions.append({
            "id": q["_question_id"], "question": q["question"], "has_answer": q["_answerable"],
            "refused": refused, "refused_by": None if not refused else
            "threshold" if q["gated_before_model"] else "model",
            "answer": q["answer"].removeprefix("INSUFFICIENT_EVIDENCE").strip(),
            "score": round(q["top_score"], 2),
            "excerpts": [{"id": e["chunk_id"], "similarity": round(e["similarity"], 2),
                          "cited": e["cited"]} for e in q["evidence"]],
        })
    return {"questions": questions, "excerpts": excerpts}


def build_live() -> dict[str, Any]:
    """Counts from the one test of the live models. Their replies stay out of the public files."""
    r = json.loads((ROOT / "website/live/results.json").read_text())
    count = lambda *outcomes: sum(q["outcome"] in outcomes for q in r["questions"])  # noqa: E731
    refused, answered = count("correct refusal"), count("answered anyway")
    return {
        "questions": len(r["questions"]), "answerable": len(r["questions"]) - refused - answered,
        "correct": count("correct"), "wrong": count("wrong", "no reply"), "wrongly_refused": count("wrongly refused"),
        "no_answer": refused + answered, "refused": refused, "answered_anyway": answered,
        "pages": len(r["pages"]), **r["page_counts"], "runs": r["runs"], "marked_by": r["marked_by"],
        "later": r["later"],
    }


def build_results(documents: list[dict[str, Any]], questions: list[dict[str, Any]]) -> dict[str, Any]:
    load = lambda p: json.loads((ROOT / p).read_text())  # noqa: E731
    m, h, r = load("data/out/metrics.json"), load("data/holdout/metrics.json"), \
        load("data/public_docs/results.json")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    errors, clean, rag, c = m["auto_approval_errors"], m["uninjected_errors"], m["rag"], r["counts"]
    a, also = c["All"], r["also_counted"]
    version = lambda v: {  # noqa: E731
        "approved": v["auto_approved"], "wrong": v["auto_approved_with_wrong_field"],
        "f1": v["fields"]["f1"], "invented": v["fields"]["false_positive"]}
    return {
        "original": {
            "documents": m["run"]["documents"], "commit": m["run"]["git_sha"],
            "f1": m["extraction"]["overall"]["f1"],
            "f1_text": m["extraction"]["by_text_source"]["text_layer"]["f1"],
            "f1_scans": m["extraction"]["by_text_source"]["ocr"]["f1"],
            "planted": m["defects"]["total_defects"], "caught": m["defects"]["detected"],
            "approved": errors["auto_approved"], "wrong": errors["with_wrong_field"],
            "empty_box_as_name": errors["causes"]["placeholder_read_as_name"],
            "name_reversed": errors["causes"]["passport_name_reversed"],
            "lowest_wrong_score": clean["auto_approved_confidence_min"],
            "unplanted": clean["documents"], "unplanted_errors": clean["with_extraction_error"],
            "unplanted_caught": clean["routed_to_review"],
        },
        "v11": {"documents": h["new"]["documents"], "old": version(h["old"]), "new": version(h["new"])},
        "summaries": {
            "questions": rag["questions"], "answerable": rag["answerable"],
            "no_answer": rag["unanswerable"], "refused": rag["correct_refusals"],
            "citation_precision": rag["citation_precision"],
        },
        "real": {
            "documents": r["run"]["documents"], "questions": a["questions"],
            "answerable": a["answerable"], "correct": a["correct answer"], "wrong": a["wrong answer"],
            "wrongly_refused": a["refused, but the answer is there"],
            "no_answer": a["questions"] - a["answerable"], "refused": a["correct refusal"],
            "answered_anyway": a["answered, but there is no answer"],
            "right_page": a["right page found"], "answered": a["answered"],
            "citation_correct": a["citation correct"],
            "refused_by_threshold": a["refused by the threshold"],
            "cited_unseen": len(also["cited_an_excerpt_never_shown"]),
            "search_missed": len(also["failed_because_the_search_missed_the_fact"]),
            "model_misread": len(also["failed_although_the_model_had_the_fact"]),
            "lowest": r["correct_answers_range"]["lowest"], "highest": r["correct_answers_range"]["highest"],
            "marked_by": r["marked_by"], "questions_checked": r["questions_checked"],
            "languages": [{"name": n, "answerable": c[n]["answerable"], "correct": c[n]["correct answer"],
                           "no_answer": c[n]["questions"] - c[n]["answerable"],
                           "refused": c[n]["correct refusal"]} for n in ("English", "Hindi", "Telugu")],
            "marks": [{"id": q["id"], "language": q["language"], "outcome": q["outcome"],
                       "reason": q["reason"], "close_call": q["close_call"]} for q in r["answers"]],
        },
        "live": build_live(),
        "settings": {
            "model": m["run"]["model"], "embed_model": cfg["rag"]["embed_model"].split("/")[-1],
            "weights": {k: cfg["scoring"]["weights"][k] for k in ("llm_confidence", "validator", "ocr_quality")},
            "review_threshold": cfg["scoring"]["review_threshold"],
            "evidence_threshold": cfg["rag"]["min_evidence_score"], "excerpts": cfg["rag"]["top_k_final"],
            "mean_seconds": round(m["performance"]["model_latency_s"]["mean"], 1),
        },
        "site": {
            "documents": len(documents), "recorded_questions": len(questions),
            "summaries": SUMMARIES,
            "approved": sum(d["outcome"] == "approved" for d in documents),
            "approved_wrong": sum(d["outcome"] == "approved_wrong" for d in documents),
            "review": sum(d["outcome"] == "review" for d in documents),
        },
    }


def write(name: str, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    (CONTENT / name).write_text(text)
    print(f"  {name}: {len(text) / 1024:.0f} KB")


def main() -> int:
    (CONTENT / "pages").mkdir(parents=True, exist_ok=True)
    documents = [build_document(entry) for entry in PUBLISH["documents"]]
    qa = build_questions()
    results = build_results(documents, qa["questions"])
    write("documents.json", documents)
    write("questions.json", qa)
    write("results.json", results)
    write("summaries.json", build_summaries())
    write("settings.json", results["settings"])
    write("titles.json", [{"slug": d["slug"], "title": d["title"]} for d in documents])
    # The home page carries its example with it, so it appears without waiting for the API.
    write("home.json", {"example": documents[0], **{k: results[k] for k in ("original", "v11", "site", "live")},
                        "real": {k: v for k, v in results["real"].items() if k != "marks"}})
    pages = list((CONTENT / "pages").glob("*.webp"))
    print(f"  {len(pages)} images, {sum(p.stat().st_size for p in pages) / 1024:.0f} KB")
    for d in documents:
        placed = sum(f["box"] is not None for f in d["fields"])
        print(f"  {d['slug']:11} {d['outcome']:15} {placed}/{len(d['fields'])} fields placed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
