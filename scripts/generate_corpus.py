"""Generate the synthetic BFSI corpus and its ground-truth labels.

Everything produced here is fake. ``Faker`` with the ``en_IN`` locale, seeded, so two
runs produce an identical corpus and the evaluation numbers stay comparable.

Every page is marked SYNTHETIC, and every Aadhaar number starts with 0 or 1, which UIDAI
never issues. **This is not the exact set behind the published results.** That one had no mark
and different Aadhaar numbers, and is not in this repository. Everything else on the pages is
the same.

**On Aadhaar and the generated PDFs.** A real Aadhaar document contains a full 12-digit
number, and so do the synthetic ones in ``data/raw/``: they are *inputs*, standing in for
documents a bank would receive. The privacy rule applies to everything ClauseIQ
*produces*. Ground-truth labels, extraction artifacts, the database and the logs store
only the masked form, and ``make privacy`` enforces that over the output surfaces.
``data/raw/`` is git-ignored and regenerable.

A quarter of documents are rendered as genuinely **image-only** pages: rasterized,
degraded (rotation, blur, sensor noise, JPEG artifacts) and re-embedded with no text
layer at all. Their text is recoverable only through OCR, so the fallback path and its
confidence signal are really exercised rather than simulated.
"""

from __future__ import annotations

import argparse
import io
import json
import random
import shutil
import sys
from datetime import date
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.logging_setup import get_logger  # noqa: E402
from clauseiq.privacy import assert_no_full_aadhaar  # noqa: E402

import _corpus_docs as docs  # noqa: E402
from _corpus_people import Person, build_people  # noqa: E402

log = get_logger("clauseiq.corpus")

# 30 KYC documents split across the four officially valid document types.
KYC_MIX = (
    ("kyc_pan", 9),
    ("kyc_aadhaar", 8),
    ("kyc_passport", 7),
    ("kyc_address_proof", 6),
)


def to_scanned_pdf(pdf_bytes: bytes, rng: random.Random, dpi: int = 170) -> bytes:
    """Re-render a PDF as degraded, image-only pages with no text layer.

    The degradation chain mimics a desk scanner: a small skew, optical blur, sensor
    noise, a paper tint and lossy JPEG compression. Strong enough that OCR has real work
    to do, mild enough that a competent OCR engine can still read it.
    """
    import pymupdf
    from PIL import Image, ImageEnhance, ImageFilter

    npr = np.random.default_rng(rng.randint(0, 2**31 - 1))

    src = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = pymupdf.open()
    try:
        for page in src:
            pix = page.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

            img = img.rotate(
                rng.uniform(-1.0, 1.0), resample=Image.BICUBIC,
                fillcolor=(255, 255, 255), expand=False,
            )
            img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.65)))
            img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.84, 0.96))
            img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.95, 1.02))

            arr = np.asarray(img).astype(np.int16)
            arr += npr.normal(0.0, rng.uniform(3.0, 7.0), arr.shape).astype(np.int16)
            tint = np.array([0, -2, -5], dtype=np.int16)   # faint warm paper cast
            arr = np.clip(arr + tint, 0, 255).astype(np.uint8)
            img = Image.fromarray(arr)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=rng.randint(62, 80))

            new_page = out.new_page(width=page.rect.width, height=page.rect.height)
            new_page.insert_image(new_page.rect, stream=buf.getvalue())

        # Clear the creation and modification timestamps PyMuPDF would embed, so a
        # rasterized page is byte-reproducible like the text-layer pages already are.
        out.set_metadata({})
        return out.tobytes(garbage=3, deflate=True, no_new_id=True)
    finally:
        src.close()
        out.close()


def has_text_layer(pdf_bytes: bytes, min_chars: int = 50) -> bool:
    """True when the PDF yields extractable text. Used to assert scans really are scans."""
    import pymupdf

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        total = sum(len((page.get_text() or "").strip()) for page in doc)
        return total >= min_chars
    finally:
        doc.close()


def page_count(pdf_bytes: bytes) -> int:
    import pymupdf

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc.page_count
    finally:
        doc.close()


def plan_corpus(cfg, rng: random.Random) -> list[tuple[str, int]]:
    """Return the ordered list of ``(doc_type, index)`` to build."""
    plan: list[tuple[str, int]] = []
    kyc_target = int(cfg.get("corpus.kyc_count"))
    scaled = [(t, max(1, round(n * kyc_target / 30))) for t, n in KYC_MIX]
    # Correct any rounding drift so the total matches the configured count exactly.
    while sum(n for _, n in scaled) > kyc_target:
        i = max(range(len(scaled)), key=lambda j: scaled[j][1])
        scaled[i] = (scaled[i][0], scaled[i][1] - 1)
    while sum(n for _, n in scaled) < kyc_target:
        i = min(range(len(scaled)), key=lambda j: scaled[j][1])
        scaled[i] = (scaled[i][0], scaled[i][1] + 1)

    for doc_type, count in scaled:
        for i in range(count):
            plan.append((doc_type, i + 1))
    for i in range(int(cfg.get("corpus.loan_count"))):
        plan.append(("loan_agreement", i + 1))
    for i in range(int(cfg.get("corpus.claim_count"))):
        plan.append(("insurance_claim", i + 1))
    return plan


def assign_defects(
    plan: list[tuple[str, int]], target: int, rng: random.Random
) -> dict[int, str]:
    """Spread ``target`` defects evenly across every defect type.

    Sampling documents at random and then picking an applicable defect concentrates the
    result on the defects every document type shares, and can leave a type-specific
    defect (``invalid_pan`` applies only to a PAN card) with zero or one example. A
    per-defect detection rate computed on one document is noise, so instead this walks
    the defect types round-robin and, for each, claims an eligible unassigned document.
    """
    eligible: dict[str, list[int]] = {d: [] for d in docs.DEFECTS}
    for i, (doc_type, _) in enumerate(plan):
        for d in docs.APPLICABLE_DEFECTS[doc_type]:
            eligible[d].append(i)
    for d in eligible:
        rng.shuffle(eligible[d])

    assigned: dict[int, str] = {}
    # Rarest defects first: they have the fewest eligible documents to compete for.
    order = sorted(docs.DEFECTS, key=lambda d: len(eligible[d]))
    while len(assigned) < target:
        progressed = False
        for d in order:
            if len(assigned) >= target:
                break
            while eligible[d]:
                candidate = eligible[d].pop()
                if candidate not in assigned:
                    assigned[candidate] = d
                    progressed = True
                    break
        if not progressed:
            break   # every eligible document already carries a defect
    return assigned


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate the ClauseIQ synthetic corpus.")
    ap.add_argument("--clean", action="store_true", help="delete existing corpus first")
    ap.add_argument("--limit", type=int, default=0, help="generate only the first N documents")
    args = ap.parse_args()

    cfg = load_config()
    seed = int(cfg.get("project.seed"))
    rng = random.Random(seed)

    as_of = date.fromisoformat(str(cfg.get("corpus.as_of_date")))
    docs.set_as_of(as_of)

    raw_dir = cfg.path_for("raw")
    labels_dir = cfg.path_for("labels")
    if args.clean:
        for d in (raw_dir, labels_dir):
            if d.exists():
                shutil.rmtree(d)
    raw_dir.mkdir(parents=True, exist_ok=True)
    labels_dir.mkdir(parents=True, exist_ok=True)

    plan = plan_corpus(cfg, rng)
    if args.limit:
        plan = plan[: args.limit]

    people = build_people(count=max(20, len(plan) // 3), seed=seed, as_of=as_of)
    scanned_fraction = float(cfg.get("corpus.scanned_fraction"))
    defect_fraction = float(cfg.get("corpus.defect_fraction"))

    # Decide scanned/defective up front from a seeded shuffle, so the mix is exact
    # rather than approximate and is identical between runs.
    n = len(plan)
    scanned_idx = set(rng.sample(range(n), k=int(round(n * scanned_fraction))))
    defect_by_index = assign_defects(plan, int(round(n * defect_fraction)), rng)

    manifest: list[dict] = []
    counts = {"scanned": 0, "defective": 0, "pages": 0}
    defect_tally: dict[str, int] = {}

    for i, (doc_type, seq) in enumerate(plan):
        person: Person = people[i % len(people)]
        is_scanned = i in scanned_idx

        defect: str | None = defect_by_index.get(i)

        pdf_bytes, gt_fields, extra = docs.build(doc_type, person, rng, defect)

        if is_scanned:
            pdf_bytes = to_scanned_pdf(pdf_bytes, rng)
            if has_text_layer(pdf_bytes):
                raise RuntimeError(
                    f"{doc_type}_{seq:03d} was meant to be image-only but still has a "
                    "text layer; the OCR path would not be exercised"
                )
            counts["scanned"] += 1

        doc_id = f"{doc_type}_{seq:03d}"
        pdf_path = raw_dir / f"{doc_id}.pdf"
        pdf_path.write_bytes(pdf_bytes)

        n_pages = page_count(pdf_bytes)
        counts["pages"] += n_pages
        if defect:
            counts["defective"] += 1
            defect_tally[defect] = defect_tally.get(defect, 0) + 1

        label = {
            "doc_id": doc_id,
            "doc_type": doc_type,
            "source_file": pdf_path.name,
            "customer_id": person.customer_id,
            # Stands in for the customer master record a bank would hold. The
            # reference-name validator compares against this.
            "reference_name": person.full_name,
            "is_scanned": is_scanned,
            "n_pages": n_pages,
            "defects": [defect] if defect else [],
            "fields": gt_fields,
            "signals": extra,
        }
        # Labels are an output: they must never contain a full Aadhaar.
        assert_no_full_aadhaar(label, context=f"ground-truth label {doc_id}")
        (labels_dir / f"{doc_id}.json").write_text(json.dumps(label, indent=2) + "\n")
        manifest.append(
            {k: label[k] for k in
             ("doc_id", "doc_type", "customer_id", "is_scanned", "n_pages", "defects")}
        )

        log.debug("built %s scanned=%s defect=%s", doc_id, is_scanned, defect)

    manifest_path = labels_dir / "_manifest.json"
    by_type: dict[str, int] = {}
    for row in manifest:
        by_type[row["doc_type"]] = by_type.get(row["doc_type"], 0) + 1
    manifest_path.write_text(
        json.dumps(
            {
                "seed": seed,
                "as_of_date": as_of.isoformat(),
                "total_documents": len(manifest),
                "total_pages": counts["pages"],
                "by_doc_type": by_type,
                "scanned_documents": counts["scanned"],
                "defective_documents": counts["defective"],
                "defects_by_type": dict(sorted(defect_tally.items())),
                "documents": manifest,
            },
            indent=2,
        )
        + "\n"
    )

    print(f"\nGenerated {len(manifest)} documents, {counts['pages']} pages")
    print(f"  by type        : {by_type}")
    print(f"  image-only     : {counts['scanned']} (no text layer, OCR required)")
    print(f"  with a defect  : {counts['defective']}")
    print(f"  defect mix     : {dict(sorted(defect_tally.items()))}")
    print(f"  PDFs           -> {raw_dir}")
    print(f"  labels         -> {labels_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
