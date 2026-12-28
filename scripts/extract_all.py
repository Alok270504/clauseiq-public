"""Run the pipeline over the whole corpus and persist one artifact per document.

Classification is **not** forced here: the point is to measure the pipeline a bank would
actually run, where a misclassified document gets the wrong schema and therefore the wrong
fields. The evaluator reports classification accuracy separately so the two effects can be
told apart, and treats every field of a misclassified document as missed rather than
quietly excluding it.

Responses are cached by ``(doc_hash, prompt_version, model, params)``, so an interrupted
run resumes almost instantly and a re-run is free.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config, load_dotenv_if_present  # noqa: E402
from clauseiq.extract import extract_document  # noqa: E402
from clauseiq.extract.backends import get_backend  # noqa: E402
from clauseiq.logging_setup import get_logger  # noqa: E402
from clauseiq.review import enqueue  # noqa: E402

log = get_logger("clauseiq.run")


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract the whole corpus.")
    ap.add_argument("--backend", default=None, help="ollama | heuristic | anthropic")
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--doc-type", default=None, help="only this document type")
    ap.add_argument("--out", default=None, help="output directory for artifacts")
    ap.add_argument("--no-queue", action="store_true", help="skip the review queue")
    ap.add_argument("--no-images", action="store_true", help="skip saving page images")
    args = ap.parse_args()

    load_dotenv_if_present()
    cfg = load_config()
    backend = get_backend(args.backend, args.model)

    labels_dir = cfg.path_for("labels")
    raw_dir = cfg.path_for("raw")
    out_dir = Path(args.out) if args.out else cfg.path_for("out") / f"extractions_{backend.name}"
    out_dir.mkdir(parents=True, exist_ok=True)

    label_paths = sorted(p for p in labels_dir.glob("*.json") if not p.name.startswith("_"))
    labels = [json.loads(p.read_text()) for p in label_paths]
    if args.doc_type:
        labels = [l for l in labels if l["doc_type"] == args.doc_type]
    if args.limit:
        labels = labels[: args.limit]

    if not labels:
        print("no labelled documents found; run `make data` first")
        return 1

    print(f"extracting {len(labels)} document(s) with backend={backend.name} "
          f"model={backend.model}")
    print(f"artifacts -> {out_dir}\n", flush=True)

    started = time.perf_counter()
    done = cached = failed = 0
    for i, label in enumerate(labels, start=1):
        doc_id = label["doc_id"]
        pdf = raw_dir / f"{doc_id}.pdf"
        if not pdf.exists():
            print(f"  [{i}/{len(labels)}] {doc_id}: PDF missing, skipped")
            failed += 1
            continue
        try:
            doc = extract_document(
                pdf, doc_id=doc_id, backend=backend,
                reference_name=label.get("reference_name"),
                save_images=not args.no_images,
            )
        except Exception as exc:
            print(f"  [{i}/{len(labels)}] {doc_id}: FAILED {type(exc).__name__}: {exc}",
                  flush=True)
            failed += 1
            continue

        payload = doc.as_dict()
        # Carry the label's identity through so the evaluator needs no second lookup.
        payload["_label"] = {
            "doc_type": label["doc_type"],
            "is_scanned": label.get("is_scanned", False),
            "defects": label.get("defects", []),
            "customer_id": label.get("customer_id"),
        }
        (out_dir / f"{doc_id}.json").write_text(json.dumps(payload, indent=2) + "\n")

        if not args.no_queue:
            try:
                enqueue(doc, actor=f"pipeline:{backend.name}")
            except Exception as exc:
                log.warning("queueing %s failed: %s", doc_id, exc)

        done += 1
        cached += bool(doc.cache_hit)
        elapsed = time.perf_counter() - started
        rate = elapsed / done
        remaining = rate * (len(labels) - i)
        print(
            f"  [{i}/{len(labels)}] {doc_id:26} {doc.doc_type:20} "
            f"conf={doc.document_confidence:.2f} "
            f"{'REVIEW' if doc.requires_review else 'auto  '} "
            f"{doc.latency_s:6.1f}s{' (cached)' if doc.cache_hit else ''} "
            f"eta {remaining / 60:.0f}m",
            flush=True,
        )

    total = time.perf_counter() - started
    print(f"\n{done} extracted, {cached} from cache, {failed} failed, "
          f"{total / 60:.1f} minutes total")
    print(f"artifacts in {out_dir}")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
