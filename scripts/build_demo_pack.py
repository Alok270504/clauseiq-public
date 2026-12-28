"""Build the self-contained payload a public replay demo serves.

A public deployment cannot run the model: ``gemma3:4b`` needs about 3.6 GB resident and
the affordable hosting tiers give 512 MB. So the demo ships **recorded real outputs**
rather than a crippled live pipeline, and says so on every page.

What this writes into ``data/demo/``:

* ``extractions/`` - the 70 extraction artifacts from the committed run. Real model
  output, not fixtures: each carries the model, prompt version, OCR engine and commit
  that produced it.
* ``pages/`` - page images, already masked, re-encoded smaller. The originals are ~223 KB each at 200 DPI,
  which is 20 MB for 90 pages and more than a repository should carry for a demo. They are
  downscaled to the width the console actually displays.
* ``qa_pack.json`` - the answer, citations and full retrieved evidence for every question
  in the labelled set, captured from the response cache.
* ``manifest.json`` - provenance, so nobody has to guess what the demo is showing.

The Q&A pack is what lets the demo drop torch, sentence-transformers and ChromaDB from
its runtime: answering a *recorded* question needs no embedding model. Questions outside
the recorded set get an explicit "not in this demo" response rather than a misleading
"insufficient evidence", because those two mean completely different things and conflating
them would misrepresent the retrieval gate.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.logging_setup import get_logger  # noqa: E402

log = get_logger("clauseiq.demo.build")

# The console renders page images in a column roughly 700 px wide on a typical screen, so
# anything beyond ~1100 px is bytes nobody sees.
IMAGE_MAX_WIDTH = 1100
IMAGE_QUALITY = 72


def normalise_question(text: str) -> str:
    """Key questions on a normalised form so trivial differences still match.

    Case, surrounding whitespace and a trailing question mark should not decide whether a
    visitor gets the recorded answer.
    """
    return " ".join((text or "").lower().replace("?", " ").split())


def build_qa_pack(limit: int = 0) -> dict[str, dict]:
    """Capture the answer and evidence for every labelled question, from cache."""
    from clauseiq import service

    cfg = load_config()
    qa_path = cfg.path_for("qa_set")
    if not qa_path.exists():
        qa_path = REPO_ROOT / "data/qa_set.json"
    questions = json.loads(qa_path.read_text())["questions"]
    if limit:
        questions = questions[:limit]

    pack: dict[str, dict] = {}
    for i, q in enumerate(questions, start=1):
        text = q["question"]
        print(f"  [{i}/{len(questions)}] {q['id']}: {text[:58]}", flush=True)
        payload = service.ask(text, role="evaluator", channel="api")
        payload["_question_id"] = q["id"]
        payload["_answerable"] = q["answerable"]
        pack[normalise_question(text)] = payload
    return pack


def copy_extractions(target: Path) -> int:
    cfg = load_config()
    source = cfg.path_for("out") / f"extractions_{cfg.get('llm.backend')}"
    if not source.exists():
        raise FileNotFoundError(
            f"no extraction artifacts at {source}. Run `make extract` first."
        )
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    for path in sorted(source.glob("*.json")):
        shutil.copy2(path, target / path.name)
        count += 1
    return count


def demo_image(image: Any) -> bytes:
    """Shrink a page image to what the console displays."""
    from PIL import Image

    if image.width > IMAGE_MAX_WIDTH:
        height = round(image.height * IMAGE_MAX_WIDTH / image.width)
        image = image.resize((IMAGE_MAX_WIDTH, height), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=IMAGE_QUALITY, optimize=True)
    return buffer.getvalue()


def copy_page_images(target: Path) -> tuple[int, int]:
    """Re-encode page images smaller. Returns ``(count, total_bytes)``.

    This folder is committed and published, so two things are refused. Pages of documents
    that are not in the demo, because uploads keep their images in the same place, and any
    image on which a full Aadhaar number can still be read.
    """
    from PIL import Image

    from clauseiq.ingest.masking import find_numbers

    cfg = load_config()
    source = cfg.path_for("pages")
    if not source.exists():
        log.warning("no page images at %s; the review view will have no source pane", source)
        return 0, 0

    target.mkdir(parents=True, exist_ok=True)
    documents = {p.stem for p in (target.parent / "extractions").glob("*.json")}
    count = total = 0
    for image_path in sorted(source.rglob("*.jpg")):
        relative = image_path.relative_to(source)
        if relative.parts[0] not in documents:
            continue
        with Image.open(image_path) as img:
            if find_numbers(img):
                raise RuntimeError(
                    f"{relative} shows a full Aadhaar number. Run `make extract` to rebuild "
                    "the page images, which masks them."
                )
            encoded = demo_image(img)
        out_path = target / relative
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(encoded)
        total += len(encoded)
        count += 1
    return count, total


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the public demo payload.")
    ap.add_argument("--qa-limit", type=int, default=0, help="only the first N questions")
    ap.add_argument("--skip-images", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    demo_dir = REPO_ROOT / "data/demo"
    demo_dir.mkdir(parents=True, exist_ok=True)

    print("copying extraction artifacts...")
    n_artifacts = copy_extractions(demo_dir / "extractions")
    print(f"  {n_artifacts} artifacts")

    n_images = image_bytes = 0
    if not args.skip_images:
        print("re-encoding page images...")
        n_images, image_bytes = copy_page_images(demo_dir / "pages")
        print(f"  {n_images} images, {image_bytes / 1e6:.1f} MB")

    print("capturing recorded answers for the labelled question set...")
    pack = build_qa_pack(limit=args.qa_limit)
    (demo_dir / "qa_pack.json").write_text(
        json.dumps(pack, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"  {len(pack)} questions")

    # Provenance, taken from the artifacts themselves rather than restated by hand.
    sample = json.loads(
        next((demo_dir / "extractions").glob("*.json")).read_text()
    )
    manifest = {
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "artifacts": n_artifacts,
        "page_images": n_images,
        "page_image_bytes": image_bytes,
        "questions": len(pack),
        "provenance": {
            "model": sample.get("model"),
            "prompt_version": sample.get("prompt_version"),
            "git_sha": sample.get("git_sha"),
            "mode": sample.get("mode"),
            "corpus_as_of": str(cfg.get("corpus.as_of_date", "unpinned")),
        },
        "note": (
            "Recorded real outputs from a local run, not fixtures and not fabricated. "
            "A public deployment cannot host the model, so the demo replays this run. "
            "Questions outside the recorded set return an explicit not-in-demo response "
            "rather than a misleading insufficient-evidence refusal."
        ),
    }
    (demo_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    total = sum(f.stat().st_size for f in demo_dir.rglob("*") if f.is_file())
    print(f"\ndemo pack at {demo_dir.relative_to(REPO_ROOT)}: {total / 1e6:.1f} MB")
    print(f"  provenance: {manifest['provenance']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
