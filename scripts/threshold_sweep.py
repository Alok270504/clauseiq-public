"""Choose the review threshold from data instead of asserting it.

The threshold decides what a human sees, so picking it by intuition would undermine the
whole design. This sweeps candidate thresholds over the actual run and reports, for each,
how much work is auto-approved and how many genuinely defective documents would escape.

The selection rule encodes the product judgement explicitly: **maximise auto-approval
subject to catching every defective document.** Recall is not traded away for throughput,
because a defect reaching a customer file costs far more than a clean document getting a
second look. If no threshold achieves full recall, the rule falls back to the highest
recall available and says so.

Routing is re-derived per threshold rather than re-run: a validator failure, a failed
Aadhaar checksum, a hidden page, an ingestion error or an empty extraction forces review at
*any* threshold, so the threshold only governs documents that are otherwise clean.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config  # noqa: E402

CANDIDATES = [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90]


def forced_to_review(artifact: dict) -> bool:
    """Reasons that force review regardless of the threshold."""
    if not artifact.get("fields"):
        return True
    if artifact.get("errors"):
        return True
    if artifact.get("doc_type") == "unknown":
        return True
    if artifact.get("aadhaar_checksum_valid") is False:
        return True
    if any(p.get("image_status") == "withheld" for p in artifact.get("pages", [])):
        return True
    return any(f.get("validation_status") == "fail" for f in artifact["fields"])


def sweep(artifacts: list[dict], labels: dict[str, dict]) -> list[dict]:
    rows = []
    for threshold in CANDIDATES:
        auto = review = 0
        caught = missed = flagged_clean = passed_clean = 0
        for artifact in artifacts:
            label = labels.get(artifact["doc_id"])
            if not label:
                continue
            flagged = forced_to_review(artifact) or \
                float(artifact.get("document_confidence", 0.0)) < threshold
            defective = bool(label.get("defects"))
            if flagged:
                review += 1
                caught += defective
                flagged_clean += not defective
            else:
                auto += 1
                missed += defective
                passed_clean += not defective
        total = auto + review
        defective_total = caught + missed
        rows.append({
            "threshold": threshold,
            "auto_approved": auto,
            "routed": review,
            "pct_auto": round(auto / total, 4) if total else 0.0,
            "defect_recall": round(caught / defective_total, 4) if defective_total else 0.0,
            "defects_missed": missed,
            "routing_precision": round(caught / review, 4) if review else 0.0,
            "false_alarm_rate": round(
                flagged_clean / (flagged_clean + passed_clean), 4
            ) if (flagged_clean + passed_clean) else 0.0,
        })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Sweep the review threshold.")
    ap.add_argument("--artifacts", default=None)
    ap.add_argument("--out", default="data/out/threshold_sweep.json")
    args = ap.parse_args()

    cfg = load_config()
    artifacts_dir = Path(args.artifacts) if args.artifacts else \
        cfg.path_for("out") / f"extractions_{cfg.get('llm.backend')}"
    artifacts = [json.loads(p.read_text()) for p in sorted(artifacts_dir.glob("*.json"))]
    if not artifacts:
        print(f"no artifacts in {artifacts_dir}; run `make extract` first")
        return 1

    labels = {}
    for path in sorted(cfg.path_for("labels").glob("*.json")):
        if path.name.startswith("_"):
            continue
        label = json.loads(path.read_text())
        labels[label["doc_id"]] = label

    rows = sweep(artifacts, labels)
    full_recall = [r for r in rows if r["defect_recall"] >= 1.0]
    if full_recall:
        best = max(full_recall, key=lambda r: r["pct_auto"])
        rule = "highest auto-approval among thresholds that catch every defect"
    else:
        best = max(rows, key=lambda r: (r["defect_recall"], r["pct_auto"]))
        rule = "no threshold caught every defect; highest recall available"

    configured = float(cfg.get("scoring.review_threshold"))

    print(f"threshold sweep over {len(artifacts)} documents\n")
    print(f"{'thresh':>7} {'auto%':>7} {'inj. caught':>14} {'missed':>7} "
          f"{'route prec':>11} {'false alarm':>12}")
    for r in rows:
        marker = ""
        if r["threshold"] == best["threshold"]:
            marker += "  <- recommended"
        if abs(r["threshold"] - configured) < 1e-9:
            marker += "  (configured)"
        print(f"{r['threshold']:>7.2f} {r['pct_auto'] * 100:>6.1f}% "
              f"{r['defect_recall'] * 100:>13.1f}% {r['defects_missed']:>7} "
              f"{r['routing_precision'] * 100:>10.1f}% "
              f"{r['false_alarm_rate'] * 100:>11.1f}%{marker}")

    print(f"\nselection rule: {rule}")
    print(f"recommended: {best['threshold']:.2f} "
          f"({best['pct_auto']:.1%} auto-approved, "
          f"{best['defect_recall']:.1%} of injected defects caught)")
    if abs(best["threshold"] - configured) > 1e-9:
        print(f"\nconfig.yaml has scoring.review_threshold = {configured:.2f}. "
              f"Consider {best['threshold']:.2f}.")
    else:
        print(f"\nconfig.yaml already uses {configured:.2f}.")

    out = REPO_ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(
        {"documents": len(artifacts), "configured": configured,
         "recommended": best["threshold"], "selection_rule": rule, "sweep": rows},
        indent=2) + "\n")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
