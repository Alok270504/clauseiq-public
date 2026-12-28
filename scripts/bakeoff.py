"""Measure candidate local models and pick the extraction default.

The configured default must be a measured choice, not a guess, because the 8 GB memory
ceiling on the target machine makes the obvious "bigger is better" answer potentially
wrong: a 7B model that swaps is slower *and* less usable than a 4B that fits.

For each candidate this records kind-aware field accuracy on one document of every type,
mean wall-clock latency, generation throughput, resident memory as Ollama reports it, and
any hard failures. Results are written into ASSUMPTIONS.md between markers.

Documents with a text layer only: mixing OCR'd scans in would confound model quality with
OCR quality, and the two need separating to act on either.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config  # noqa: E402
from clauseiq.evaluation.matching import values_match  # noqa: E402
from clauseiq.extract import extract_document  # noqa: E402
from clauseiq.extract.backends.ollama_backend import OllamaBackend  # noqa: E402
from clauseiq.extract.cache import ResponseCache  # noqa: E402
from clauseiq.logging_setup import get_logger  # noqa: E402
from clauseiq.schemas import DOC_TYPES, spec  # noqa: E402

log = get_logger("clauseiq.bakeoff")

DEFAULT_CANDIDATES = ("gemma3:4b", "phi3:mini", "qwen2.5:latest")


def installed_models() -> list[str]:
    import ollama

    try:
        tags = ollama.Client().list()
    except Exception as exc:
        print(f"cannot reach Ollama: {exc}")
        return []
    return [m.get("model") or m.get("name") for m in tags.get("models", []) if m]


def resident_size(model: str) -> str:
    """Resident memory for a loaded model, as `ollama ps` reports it."""
    try:
        out = subprocess.run(
            ["ollama", "ps"], capture_output=True, text=True, timeout=30
        ).stdout
    except Exception:
        return "unknown"
    for line in out.splitlines()[1:]:
        if line.startswith(model.split(":")[0]):
            m = re.search(r"(\d+(?:\.\d+)?\s*[KMG]B)", line)
            if m:
                return m.group(1)
    return "not resident"


def unload(model: str) -> None:
    """Free the model's memory before loading the next candidate."""
    try:
        subprocess.run(["ollama", "stop", model], capture_output=True, timeout=60)
    except Exception:
        pass
    time.sleep(2)


def sample_documents(labels_dir: Path, per_type: int) -> list[dict]:
    """One text-layer document per document type."""
    chosen: dict[str, list[dict]] = {k: [] for k in DOC_TYPES}
    for path in sorted(labels_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        label = json.loads(path.read_text())
        if label.get("is_scanned"):
            continue
        bucket = chosen.get(label["doc_type"])
        if bucket is not None and len(bucket) < per_type:
            bucket.append(label)
    return [lbl for bucket in chosen.values() for lbl in bucket]


def evaluate_model(model: str, documents: list[dict], raw_dir: Path) -> dict:
    """Run one candidate over the sample and return its measurements."""
    backend = OllamaBackend(model=model, cache=ResponseCache(enabled=False))
    matched = total = 0
    latencies: list[float] = []
    out_tokens = 0
    gen_seconds = 0.0
    failures: list[str] = []

    for label in documents:
        pdf = raw_dir / f"{label['doc_id']}.pdf"
        started = time.perf_counter()
        try:
            doc = extract_document(
                pdf, backend=backend, doc_type=label["doc_type"],
                reference_name=label.get("reference_name"), save_images=False,
            )
        except Exception as exc:
            failures.append(f"{label['doc_id']}: {type(exc).__name__}: {exc}")
            continue
        elapsed = time.perf_counter() - started
        latencies.append(elapsed)
        out_tokens += doc.completion_tokens
        gen_seconds += elapsed
        if doc.errors:
            failures.extend(f"{label['doc_id']}: {e}" for e in doc.errors)

        gt = label["fields"]
        for field in doc.fields:
            field_spec = spec(label["doc_type"]).spec_for(field.name)
            kind = field_spec.kind if field_spec else "text"
            result = values_match(kind, field.value, gt.get(field.name))
            total += 1
            matched += result.matched

    return {
        "model": model,
        "documents": len(latencies),
        "field_accuracy": round(matched / total, 4) if total else 0.0,
        "fields_matched": matched,
        "fields_total": total,
        "mean_latency_s": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "tokens_per_s": round(out_tokens / gen_seconds, 1) if gen_seconds else 0.0,
        "resident_size": resident_size(model),
        "failures": failures,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure candidate models.")
    ap.add_argument("--models", nargs="*", default=None)
    ap.add_argument("--per-type", type=int, default=1)
    ap.add_argument("--out", default="data/out/bakeoff.json")
    args = ap.parse_args()

    cfg = load_config()
    available = installed_models()
    candidates = args.models or [m for m in DEFAULT_CANDIDATES if m in available]
    missing = [m for m in (args.models or []) if m not in available]
    if missing:
        print(f"not installed, skipping: {missing}")
        candidates = [m for m in candidates if m not in missing]
    if not candidates:
        print("no candidate models available")
        return 1

    documents = sample_documents(cfg.path_for("labels"), args.per_type)
    print(f"bakeoff over {len(documents)} text-layer document(s): "
          f"{[d['doc_id'] for d in documents]}")
    print(f"candidates: {candidates}\n")

    results = []
    for model in candidates:
        print(f"--- {model} ---", flush=True)
        result = evaluate_model(model, documents, cfg.path_for("raw"))
        results.append(result)
        print(
            f"    accuracy {result['field_accuracy']:.1%} "
            f"({result['fields_matched']}/{result['fields_total']} fields)  "
            f"{result['mean_latency_s']}s/doc  {result['tokens_per_s']} tok/s  "
            f"resident {result['resident_size']}",
            flush=True,
        )
        if result["failures"]:
            print(f"    failures: {result['failures'][:3]}", flush=True)
        unload(model)

    # Rank by accuracy first; latency breaks ties. Accuracy is what the product sells.
    results.sort(key=lambda r: (-r["field_accuracy"], r["mean_latency_s"]))
    winner = results[0]

    out_path = REPO_ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(
        {"sample": [d["doc_id"] for d in documents], "results": results,
         "recommended": winner["model"]}, indent=2) + "\n")

    print(f"\nrecommended default: {winner['model']}")
    print(f"written to {out_path}")
    write_assumptions(results, winner, documents)
    return 0


def write_assumptions(results: list[dict], winner: dict, documents: list[dict]) -> None:
    """Replace the bakeoff block in ASSUMPTIONS.md with the measured table."""
    path = REPO_ROOT / "ASSUMPTIONS.md"
    if not path.exists():
        return
    rows = "\n".join(
        f"| `{r['model']}` | {r['field_accuracy']:.1%} "
        f"({r['fields_matched']}/{r['fields_total']}) | {r['mean_latency_s']}s | "
        f"{r['tokens_per_s']} | {r['resident_size']} | "
        f"{len(r['failures']) or 'none'} |"
        for r in results
    )
    block = f"""<!-- BAKEOFF_START -->
## Model selection (measured)

Candidate models were measured rather than assumed, because the 8 GB ceiling makes
"bigger is better" potentially wrong: a model that swaps is both slower and less usable
than a smaller one that fits.

Sample: one text-layer document of each of the {len(documents)} document types
({', '.join('`' + d['doc_id'] + '`' for d in documents)}). Text-layer only, so model
quality is not confounded with OCR quality. Accuracy is kind-aware field matching against
the ground-truth labels (see `src/clauseiq/evaluation/matching.py`).

| Model | Field accuracy | Mean latency/doc | Tokens/s | Resident | Failures |
|---|---|---|---|---|---|
{rows}

**Configured default: `{winner['model']}`** ({winner['field_accuracy']:.1%} on the sample,
{winner['mean_latency_s']}s per document). Ranked by accuracy first, with latency breaking
ties. Set `llm.model` in `config.yaml` to change it.

This is a small sample chosen to pick a default cheaply, not an evaluation. The reported
results in `EVAL_RESULTS.md` come from a full run over all 70 documents.
<!-- BAKEOFF_END -->"""
    text = path.read_text()
    pattern = re.compile(r"<!-- BAKEOFF_START -->.*?<!-- BAKEOFF_END -->", re.DOTALL)
    path.write_text(pattern.sub(lambda _: block, text) if pattern.search(text)
                    else text + "\n\n" + block + "\n")
    print(f"updated {path.name}")


if __name__ == "__main__":
    raise SystemExit(main())
