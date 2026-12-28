"""Generate the v1.1 holdout set: 70 synthetic documents the correction rules never saw.

The rules in ``src/clauseiq/extract/corrections.py`` were designed on the original corpus, so
their effect there proves nothing. They were committed first (``holdout.new_version`` in
``config.yaml``), and this file was written and run afterwards.

What differs from the original corpus:

* **A new seed and 70 new people**, one per document.
* **Names in several shapes**, where every original name was two plain words: three words, a
  surname of two words, initials, a single name, and names with an apostrophe or a hyphen.
  Some are printed in capitals or with a title such as "Smt.".
* **Empty fields say nothing in several ways**: N/A, None, Nil, a dash, "Not declared" and the
  like, or blank. About one in five uses wording the frozen rule does not cover, to show where
  it stops working. The rule itself decides which group a wording belongs to, not this file.
* **Passports print the name in four ways.** One of them, "SURNAME, GIVEN" on one line, is not
  covered by the rule either.
* **More passports**, 14 instead of 7, because only passports print a name in parts.
* **Aadhaar numbers start with 0 or 1**, which UIDAI never issues, so none can be a real one.

What does not differ: the page layouts, the share of scans, the injected defects and the
reference date. The templates are reused from ``_corpus_docs.py`` without being edited, so the
original corpus cannot change. It is all still synthetic, and written by the author of the rules.

**Running this does not recreate the documents behind the published v1.1 results.** Those had no
SYNTHETIC mark and are not in this repository. It would also rewrite their labels.
"""

from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.extract.corrections import correct  # noqa: E402
from clauseiq.privacy import assert_no_full_aadhaar  # noqa: E402
from clauseiq.schemas import spec  # noqa: E402
from clauseiq.validate.rules import aadhaar_check_digit  # noqa: E402

import _corpus_docs as docs  # noqa: E402
from _corpus_people import Person, build_people, make_pan  # noqa: E402
from generate_corpus import assign_defects, has_text_layer, page_count, to_scanned_pdf  # noqa: E402

# How an empty field is printed. None prints the label with nothing after it.
WORDING: dict[str, tuple[str | None, ...]] = {
    "N/A": ("N/A", "N.A.", "NA"),
    "None": ("None", "NONE"),
    "Nil": ("Nil", "NIL"),
    "a dash": ("-", "--", "\u2014"),
    "blank": (None,),
    "Not declared, Not applicable and similar": (
        "Not declared", "Not applicable", "Not provided", "Not available", "Not given"),
}
# Wording a form could well print, and the rule does not know.
UNCOVERED = "wording the rule does not cover"
UNCOVERED_WORDING: dict[str, tuple[str, ...]] = {
    "co_applicant_name": ("No co-applicant", "Single applicant", "To be added later",
                          "Sole borrower"),
    "nominee_name": ("No nominee", "To be advised", "Not yet decided", "Will inform later"),
    "hospital_or_garage": ("No treatment taken", "Treated at home"),
    "ifsc_code": ("Pay by cheque", "Cheque payment"),
    "father_name": ("Unknown", "Details awaited"),
}

# The printed label of each field that may be left empty.
LABELS = {
    "co_applicant_name": ("Co-Applicant Name",),
    "nominee_name": ("Nominee",),
    "hospital_or_garage": ("Treating Hospital", "Repairing Garage"),
    "ifsc_code": ("IFSC Code",),
    "father_name": ("Father's Name",),
}

TWO_WORD_SURNAMES = ("Das Gupta", "Roy Chowdhury", "Sen Sharma", "Dev Burman", "Pal Choudhuri")
PUNCTUATED = {
    "Male": (("Melvin", "D'Cruz"), ("Jean-Paul", "Mathew"), ("Neil", "D'Mello")),
    "Female": (("Maria", "D'Souza"), ("Anne-Marie", "Fernandes"), ("Rosy", "D'Silva")),
}


@dataclass(frozen=True)
class Name:
    """A name in the two parts a passport prints. The surname is empty for a single name."""

    given: str
    surname: str
    shape: str

    @property
    def full(self) -> str:
        return f"{self.given} {self.surname}".strip()


def make_name(shape: str, gender: str, fake, rng: random.Random) -> Name:
    first = fake.first_name_male if gender == "Male" else fake.first_name_female
    if shape == "three words":
        return Name(f"{first()} {fake.first_name_male()}", fake.last_name(), shape)
    if shape == "two-word surname":
        return Name(first(), rng.choice(TWO_WORD_SURNAMES), shape)
    if shape == "initials":
        letters = [rng.choice("ABCDGHJKLMNPRSTV") for _ in range(rng.choice([1, 2]))]
        return Name(" ".join(f"{x}." for x in letters), fake.last_name(), shape)
    if shape == "single name":
        return Name(first(), "", shape)
    if shape == "apostrophe or hyphen":
        return Name(*rng.choice(PUNCTUATED[gender]), shape)
    return Name(first(), fake.last_name(), "two words")


def in_print(name: str, style: str, gender: str, rng: random.Random) -> str:
    """The name as a form might print it."""
    if style == "capitals":
        return name.upper()
    if style == "title":
        return f"{rng.choice(['Shri', 'Mr.'] if gender == 'Male' else ['Smt.', 'Ms.'])} {name}"
    return name


def make_unissued_aadhaar(rng: random.Random, *, valid_checksum: bool = True) -> str:
    """Twelve digits starting with 0 or 1, which UIDAI never issues."""
    base = rng.choice("01") + "".join(rng.choice("0123456789") for _ in range(10))
    check = aadhaar_check_digit(base)
    return base + str(check if valid_checksum else (check + rng.randint(1, 9)) % 10)


@contextmanager
def printing(rows: dict[str, tuple[str, str | None] | None]) -> Iterator[None]:
    """Print some rows of the original templates differently.

    ``rows`` maps an original label to the label and value to print, or to None to leave the
    row out. Replaced from outside so that the original generator stays exactly as it was.
    """
    draw, aadhaar = docs._kv, docs.make_aadhaar

    def _kv(c, x, y, label, value, **options):
        row = rows.get(label, (label, value))
        if row is not None:
            draw(c, x, y, *row, **options)

    docs._kv, docs.make_aadhaar = _kv, make_unissued_aadhaar
    try:
        yield
    finally:
        docs._kv, docs.make_aadhaar = draw, aadhaar


def passport_rows(name: Name, layout: str) -> dict[str, tuple[str, str | None] | None]:
    """How the two name rows of the passport template are printed."""
    given, surname = name.given.upper(), name.surname.upper() or None
    return {
        "Surname, then Given Name(s)": {
            "Surname": ("Surname", surname), "Given Name(s)": ("Given Name(s)", given)},
        "Given Names, then Surname": {
            "Surname": ("Given Names", given), "Given Name(s)": ("Surname", surname)},
        "Last Name, then First Name": {
            "Surname": ("Last Name", surname), "Given Name(s)": ("First Name", given)},
        "SURNAME, GIVEN on one line": {
            "Surname": ("Name", f"{surname}, {given}" if surname else given),
            "Given Name(s)": None},
    }[layout]


def deal(shares: dict[str, int], rng: random.Random) -> list[str]:
    """A shuffled deck, so the mix is exact and the order is random."""
    deck = [card for card, n in shares.items() for _ in range(n)]
    rng.shuffle(deck)
    return deck


def group_of(kind: str, printed: str | None) -> str:
    """The wording group, as decided by the frozen rule."""
    if printed is None:
        return "blank"
    if correct(kind, printed, "")[1] != "empty_wording":
        return UNCOVERED
    return next((g for g, words in WORDING.items() if printed.strip("()") in words),
                "Not declared, Not applicable and similar")


def main() -> int:
    from faker import Faker

    cfg = load_config()
    seed = int(cfg.get("holdout.seed"))
    as_of = date.fromisoformat(str(cfg.get("corpus.as_of_date")))
    docs.set_as_of(as_of)
    rng = random.Random(seed)

    plan = [(t, i + 1) for t, n in cfg.get("holdout.documents").items() for i in range(int(n))]
    n = len(plan)
    people: list[Person] = build_people(count=n, seed=seed, as_of=as_of)
    fake = Faker("en_IN")
    scanned = set(rng.sample(range(n), k=round(n * float(cfg.get("corpus.scanned_fraction")))))
    defects = assign_defects(plan, round(n * float(cfg.get("corpus.defect_fraction"))), rng)

    shapes = deal(cfg.get("holdout.name_shapes"), rng)
    styles = deal(cfg.get("holdout.name_styles"), rng)
    layouts = deal(cfg.get("holdout.passport_layouts"), rng)

    # Which fields are left empty, and what each of them prints instead.
    empty: dict[int, dict[str, str | None]] = {}
    chosen: list[tuple[int, str]] = []
    for field, count in cfg.get("holdout.empty_fields").items():
        able = [
            i for i, (doc_type, _) in enumerate(plan)
            if field in spec(doc_type).field_names
            # The IFSC code is left empty only where a claim could be paid by cheque.
            and (field != "ifsc_code" or doc_type == "insurance_claim")
            # These two defects already change the field.
            and not (field == "ifsc_code" and defects.get(i) == "invalid_ifsc")
            and not (field == "father_name" and defects.get(i) == "missing_required_field")
        ]
        chosen += [(i, field) for i in rng.sample(able, k=int(count))]
    groups = deal(cfg.get("holdout.empty_wording"), rng)
    if len(groups) != len(chosen):
        raise ValueError(f"{len(chosen)} empty fields but {len(groups)} wordings in config.yaml")
    unused = {f: rng.sample(words, k=len(words)) for f, words in UNCOVERED_WORDING.items()}
    for (i, field), group in zip(chosen, groups):
        printed = unused[field].pop() if group == UNCOVERED else rng.choice(WORDING[group])
        empty.setdefault(i, {})[field] = printed

    root = REPO_ROOT / str(cfg.get("holdout.folder"))
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / "labels").mkdir(parents=True, exist_ok=True)
    manifest = []

    for i, (doc_type, seq) in enumerate(plan):
        base, defect = people[i], defects.get(i)
        name = make_name(shapes[i], base.gender, fake, rng)
        person = replace(
            base, full_name=name.full, aadhaar=make_unissued_aadhaar(rng),
            pan=make_pan(name.surname or name.given, rng))
        rows: dict[str, tuple[str, str | None] | None] = {}
        truth: dict[str, str | None] = {}
        layout = None

        if doc_type == "kyc_passport":
            style, layout = "capitals", layouts.pop()
            # Another person's name altogether is one of the injected defects.
            shown = make_name("two words", base.gender, fake, rng) \
                if defect == "name_mismatch" else name
            rows |= passport_rows(shown, layout)
            truth["full_name"] = shown.full
            printed_person = person
        else:
            style = styles.pop()
            printed_person = replace(
                person, full_name=in_print(name.full, style, base.gender, rng))

        for field in ("co_applicant_name", "nominee_name"):
            if field in spec(doc_type).field_names and field not in empty.get(i, {}):
                gender = rng.choice(["Male", "Female"])
                other = make_name(rng.choice(shapes), gender, fake, rng)
                value = in_print(other.full, rng.choice(["plain", "plain", "capitals", "title"]),
                                 gender, rng)
                truth[field] = value
                rows |= {label: (label, value) for label in LABELS[field]}
        for field, printed in empty.get(i, {}).items():
            truth[field] = None
            rows |= {label: (label, printed) for label in LABELS[field]}

        with printing(rows):
            pdf, fields, signals = docs.build(doc_type, printed_person, rng, defect)
        fields |= truth

        # Every 12-digit number on the page must be one that cannot have been issued.
        import pymupdf

        text = "\n".join(page.get_text() for page in pymupdf.open(stream=pdf, filetype="pdf"))
        for number in re.findall(r"(?<!\d)\d{4} ?\d{4} ?\d{4}(?!\d)", text):
            if number[0] not in "01":
                raise RuntimeError(f"{doc_type}_{seq:03d} prints a number that could be real")

        if i in scanned:
            pdf = to_scanned_pdf(pdf, rng)
            if has_text_layer(pdf):
                raise RuntimeError(f"{doc_type}_{seq:03d} should be image-only")

        # What is printed in every field that has no value, for scoring by wording.
        blanks = {}
        for f in spec(doc_type).fields:
            if fields[f.name] is None:
                planned = f.name in empty.get(i, {})
                printed = empty[i][f.name] if planned else {
                    ("kyc_aadhaar", "address"): "(not available)",
                    ("kyc_address_proof", "address"): "(address not printed)",
                }.get((doc_type, f.name))
                blanks[f.name] = {"printed": printed, "wording": group_of(f.kind, printed),
                                  "from_defect": not planned}

        doc_id = f"holdout_{doc_type}_{seq:03d}"
        label = {
            "doc_id": doc_id, "doc_type": doc_type, "source_file": f"{doc_id}.pdf",
            "customer_id": person.customer_id, "reference_name": person.full_name,
            "is_scanned": i in scanned, "n_pages": page_count(pdf),
            "defects": [defect] if defect else [], "fields": fields, "signals": signals,
            "holdout": {"name_shape": name.shape, "name_style": style,
                        "passport_layout": layout, "empty_fields": blanks},
        }
        assert_no_full_aadhaar(label, context=f"ground-truth label {doc_id}")
        (root / "raw" / f"{doc_id}.pdf").write_bytes(pdf)
        (root / "labels" / f"{doc_id}.json").write_text(json.dumps(label, indent=2) + "\n")
        manifest.append(label)

    planned = [b for m in manifest for b in m["holdout"]["empty_fields"].values()
               if not b["from_defect"]]
    summary = {
        "seed": seed, "as_of_date": as_of.isoformat(), "total_documents": n,
        "total_pages": sum(m["n_pages"] for m in manifest),
        "by_doc_type": dict(Counter(m["doc_type"] for m in manifest)),
        "scanned_documents": len(scanned), "defective_documents": len(defects),
        "defects_by_type": dict(sorted(Counter(defects.values()).items())),
        "empty_fields_by_wording": dict(Counter(b["wording"] for b in planned)),
        "passports_by_layout": dict(Counter(
            m["holdout"]["passport_layout"] for m in manifest if m["holdout"]["passport_layout"])),
        "names_by_shape": dict(Counter(m["holdout"]["name_shape"] for m in manifest)),
        "documents": [{k: m[k] for k in ("doc_id", "is_scanned", "n_pages", "defects")}
                      for m in manifest],
    }
    (root / "labels" / "_manifest.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "documents"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
