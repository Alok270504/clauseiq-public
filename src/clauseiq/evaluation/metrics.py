"""Metric computation for the evaluation harness.

Definitions are stated here rather than left implicit, because the headline numbers in
``EVAL_RESULTS.md`` mean nothing without them.

**Field precision and recall.** Each (document, field) pair falls into one bucket:

* ``true_positive`` - a value was predicted and it matches the label
* ``wrong_value`` - a value was predicted, a value was expected, they disagree
* ``false_positive`` - a value was predicted where the document has none
* ``false_negative`` - no value was predicted where the document has one
* ``true_negative`` - both absent, which is a correct reading of a defective document

``precision = TP / (TP + FP + WV)`` and ``recall = TP / (TP + FN + WV)``. A wrong value
counts against *both*, which is the strict reading: asserting the wrong principal is both
a false assertion and a missed correct one. True negatives are reported but excluded from
both, since rewarding a system for correctly finding nothing would let a system that
extracts nothing at all score well.

**Calibration.** Expected Calibration Error is the weighted mean gap between confidence
and accuracy across buckets. It is the number that decides whether the confidence score
deserves the weight the routing threshold gives it.

**Routing value.** The routing decision is scored as a detector of defective documents,
because that is the job human review exists to do. Recall matters more than precision
here: a defect reaching a customer file is worse than a clean document getting a glance.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from clauseiq.evaluation.matching import MatchResult, values_match
from clauseiq.schemas import DOC_TYPES, spec


# ---------------------------------------------------------------------------
# Field extraction
# ---------------------------------------------------------------------------

@dataclass
class Tally:
    true_positive: int = 0
    wrong_value: int = 0
    false_positive: int = 0
    false_negative: int = 0
    true_negative: int = 0

    def add(self, result: MatchResult) -> None:
        setattr(self, result.kind, getattr(self, result.kind) + 1)

    @property
    def predicted(self) -> int:
        return self.true_positive + self.false_positive + self.wrong_value

    @property
    def expected(self) -> int:
        return self.true_positive + self.false_negative + self.wrong_value

    @property
    def precision(self) -> float:
        return self.true_positive / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        return self.true_positive / self.expected if self.expected else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    @property
    def total(self) -> int:
        return (self.true_positive + self.wrong_value + self.false_positive
                + self.false_negative + self.true_negative)

    def as_dict(self) -> dict[str, Any]:
        return {
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "true_positive": self.true_positive,
            "wrong_value": self.wrong_value,
            "false_positive": self.false_positive,
            "false_negative": self.false_negative,
            "true_negative": self.true_negative,
        }


def _artifact_fields(artifact: dict) -> dict[str, dict]:
    return {f["name"]: f for f in artifact.get("fields", [])}


def field_metrics(artifacts: list[dict], labels: dict[str, dict]) -> dict[str, Any]:
    """Field precision/recall/F1 overall, by document type, by field and by text source."""
    overall = Tally()
    by_doc_type: dict[str, Tally] = defaultdict(Tally)
    by_field: dict[str, Tally] = defaultdict(Tally)
    by_source: dict[str, Tally] = defaultdict(Tally)
    misclassified: list[str] = []

    for artifact in artifacts:
        doc_id = artifact["doc_id"]
        label = labels.get(doc_id)
        if not label:
            continue
        true_type = label["doc_type"]
        gt_fields = label["fields"]
        source = "ocr" if label.get("is_scanned") else "text_layer"

        # A misclassified document got the wrong schema, so none of the expected fields
        # could have been produced. Every labelled value counts as missed rather than
        # being excluded, which would hide classification failures from the field numbers.
        if artifact.get("doc_type") != true_type:
            misclassified.append(doc_id)
            for name, expected in gt_fields.items():
                if expected is None:
                    continue
                result = MatchResult(False, "false_negative", None, str(expected),
                                     "document was misclassified")
                for tally in (overall, by_doc_type[true_type], by_field[name],
                              by_source[source]):
                    tally.add(result)
            continue

        predicted = _artifact_fields(artifact)
        for field_spec in spec(true_type).fields:
            name = field_spec.name
            got = (predicted.get(name) or {}).get("value")
            want = gt_fields.get(name)
            result = values_match(field_spec.kind, got, want)
            for tally in (overall, by_doc_type[true_type], by_field[name],
                          by_source[source]):
                tally.add(result)

    return {
        "overall": overall.as_dict(),
        "by_doc_type": {k: v.as_dict() for k, v in sorted(by_doc_type.items())},
        "by_field": {k: v.as_dict() for k, v in sorted(by_field.items())},
        "by_text_source": {k: v.as_dict() for k, v in sorted(by_source.items())},
        "misclassified_documents": misclassified,
    }


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classification_metrics(artifacts: list[dict], labels: dict[str, dict]) -> dict[str, Any]:
    correct = total = 0
    by_method: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    by_source: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label:
            continue
        want, got = label["doc_type"], artifact.get("doc_type", "unknown")
        method = artifact.get("classified_by", "unknown")
        source = "ocr" if label.get("is_scanned") else "text_layer"
        ok = got == want
        total += 1
        correct += ok
        by_method[method]["total"] += 1
        by_method[method]["correct"] += ok
        by_source[source]["total"] += 1
        by_source[source]["correct"] += ok
        confusion[want][got] += 1

    llm_used = by_method.get("llm", {}).get("total", 0)
    return {
        "accuracy": round(correct / total, 4) if total else 0.0,
        "correct": correct,
        "total": total,
        "by_method": {
            k: {**v, "accuracy": round(v["correct"] / v["total"], 4) if v["total"] else 0.0}
            for k, v in sorted(by_method.items())
        },
        "by_text_source": {
            k: {**v, "accuracy": round(v["correct"] / v["total"], 4) if v["total"] else 0.0}
            for k, v in sorted(by_source.items())
        },
        "llm_fallback_rate": round(llm_used / total, 4) if total else 0.0,
        "confusion": {k: dict(v) for k, v in sorted(confusion.items())},
    }


# ---------------------------------------------------------------------------
# Defect detection
# ---------------------------------------------------------------------------

def _messages(artifact: dict) -> list[tuple[str, dict]]:
    return [(f.get("validation_message") or "", f) for f in artifact.get("fields", [])]


def defect_detected(defect: str, artifact: dict) -> bool:
    """Did the pipeline raise the specific signal this defect should trigger?

    Deliberately stricter than "was the document routed to review". A document flagged for
    an unrelated reason has not had its defect detected, and crediting that would inflate
    the detection rate with coincidences.
    """
    fields = _artifact_fields(artifact)

    def failed(name: str, needle: str = "") -> bool:
        f = fields.get(name)
        if not f or f.get("validation_status") != "fail":
            return False
        return needle.lower() in (f.get("validation_message") or "").lower()

    if defect == "missing_required_field":
        return any(
            f.get("required") and not f.get("value")
            and f.get("validation_status") == "fail"
            for f in artifact.get("fields", [])
        )
    if defect == "name_mismatch":
        return any(
            f.get("kind") == "name" and f.get("validation_status") == "fail"
            and "does not match" in (f.get("validation_message") or "").lower()
            for f in artifact.get("fields", [])
        )
    if defect == "expired_document":
        return any(
            f.get("kind") == "date" and f.get("validation_status") == "fail"
            and any(k in (f.get("validation_message") or "").lower()
                    for k in ("expired", "beyond the", "in the past"))
            for f in artifact.get("fields", [])
        )
    if defect == "emi_mismatch":
        return failed("emi_amount", "reconcile")
    if defect == "invalid_pan":
        return failed("pan_number")
    if defect == "invalid_ifsc":
        return failed("ifsc_code")
    if defect == "invalid_aadhaar_checksum":
        return artifact.get("aadhaar_checksum_valid") is False
    if defect == "future_dated":
        # Two shapes: a loan sanction date in the future, and a claim intimated before
        # the incident it describes. Both are date-integrity failures.
        return any(
            f.get("kind") == "date" and f.get("validation_status") == "fail"
            and any(k in (f.get("validation_message") or "").lower()
                    for k in ("future", "before the incident"))
            for f in artifact.get("fields", [])
        )
    return bool(artifact.get("requires_review"))


def extraction_was_perfect(artifact: dict, label: dict) -> bool:
    """True when every field on this document matches its label."""
    if artifact.get("doc_type") != label["doc_type"]:
        return False
    gt = label["fields"]
    predicted = _artifact_fields(artifact)
    for field_spec in spec(label["doc_type"]).fields:
        got = (predicted.get(field_spec.name) or {}).get("value")
        if not values_match(field_spec.kind, got, gt.get(field_spec.name)).matched:
            return False
    return True


def defect_metrics(artifacts: list[dict], labels: dict[str, dict]) -> dict[str, Any]:
    """Defect detection, and an honest decomposition of the flags on clean documents.

    "Clean document routed to review" is not the same thing as a wasted review, and
    conflating them understates the system badly. A document can carry no *injected*
    defect while its *extraction* is wrong, and flagging that is precisely what review
    exists for: the system caught its own error before it reached a customer file.

    This splits those flags three ways:

    * ``warranted_extraction_error`` - no injected defect, but the extraction disagreed
      with the label, so a human was right to look.
    * ``wasted_review`` - the extraction was perfect and the document was flagged anyway.
      This is the only group that genuinely costs reviewer time for nothing.
    """
    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"detected": 0, "total": 0})
    detected = total = 0
    clean_total = clean_flagged = 0
    warranted = wasted = 0
    wasted_ids: list[str] = []
    warranted_ids: list[str] = []

    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label:
            continue
        defects = label.get("defects") or []
        if not defects:
            clean_total += 1
            if artifact.get("requires_review"):
                clean_flagged += 1
                if extraction_was_perfect(artifact, label):
                    wasted += 1
                    wasted_ids.append(artifact["doc_id"])
                else:
                    warranted += 1
                    warranted_ids.append(artifact["doc_id"])
            continue
        for defect in defects:
            hit = defect_detected(defect, artifact)
            by_type[defect]["total"] += 1
            by_type[defect]["detected"] += hit
            total += 1
            detected += hit

    return {
        "detection_rate": round(detected / total, 4) if total else 0.0,
        "detected": detected,
        "total_defects": total,
        "by_type": {
            k: {**v, "rate": round(v["detected"] / v["total"], 4) if v["total"] else 0.0}
            for k, v in sorted(by_type.items())
        },
        "clean_documents": clean_total,
        "clean_documents_flagged": clean_flagged,
        "flagged_but_extraction_was_wrong": warranted,
        "flagged_with_perfect_extraction": wasted,
        "warranted_flag_ids": sorted(warranted_ids),
        "wasted_review_ids": sorted(wasted_ids),
        # Only perfect-extraction flags waste a reviewer's time.
        "wasted_review_rate": round(wasted / clean_total, 4) if clean_total else 0.0,
        # Retained for comparison: the naive figure that treats every flag on an
        # undefected document as noise.
        "naive_false_alarm_rate": round(
            clean_flagged / clean_total, 4) if clean_total else 0.0,
    }


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def routing_metrics(artifacts: list[dict], labels: dict[str, dict]) -> dict[str, Any]:
    """Split, plus the routing decision scored as a detector of defective documents."""
    auto = review = 0
    tp = fp = fn = tn = 0
    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label:
            continue
        flagged = bool(artifact.get("requires_review"))
        defective = bool(label.get("defects"))
        auto += not flagged
        review += flagged
        if flagged and defective:
            tp += 1
        elif flagged and not defective:
            fp += 1
        elif not flagged and defective:
            fn += 1
        else:
            tn += 1

    total = auto + review
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return {
        "total": total,
        "auto_approved": auto,
        "routed_to_review": review,
        "pct_auto_approved": round(auto / total, 4) if total else 0.0,
        "pct_routed": round(review / total, 4) if total else 0.0,
        "as_defect_detector": {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(2 * precision * recall / (precision + recall), 4)
            if (precision + recall) else 0.0,
            "caught_defective": tp,
            "missed_defective": fn,
            "flagged_clean": fp,
            "passed_clean": tn,
        },
    }


# Printed where a document has no co-applicant or nominee. Not a person's name.
_PLACEHOLDERS = {"not applicable", "not declared"}


def auto_approval_errors(artifacts: list[dict], labels: dict[str, dict]) -> dict[str, Any]:
    """Count auto-approved documents that still contain a wrong field, by cause.

    Auto-approval means no rule failed, not that every field is right. Reporting the
    approval rate without this count would hide the errors nobody is asked to look at.
    """
    auto = 0
    causes = {"placeholder_read_as_name": 0, "passport_name_reversed": 0, "other": 0}
    doc_ids: list[str] = []
    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label or artifact.get("requires_review"):
            continue
        auto += 1
        if artifact.get("doc_type") != label["doc_type"]:
            doc_ids.append(artifact["doc_id"])
            causes["other"] += 1
            continue
        predicted = _artifact_fields(artifact)
        found: set[str] = set()
        for field_spec in spec(label["doc_type"]).fields:
            got = (predicted.get(field_spec.name) or {}).get("value")
            want = label["fields"].get(field_spec.name)
            if values_match(field_spec.kind, got, want).matched:
                continue
            if want is None and str(got).strip().lower() in _PLACEHOLDERS:
                found.add("placeholder_read_as_name")
            elif (label["doc_type"] == "kyc_passport" and got and want
                  and sorted(got.lower().split()) == sorted(want.lower().split())):
                found.add("passport_name_reversed")
            else:
                found.add("other")
        if found:
            doc_ids.append(artifact["doc_id"])
            for cause in found:
                causes[cause] += 1
    return {"auto_approved": auto, "with_wrong_field": len(doc_ids), "causes": causes,
            "doc_ids": sorted(doc_ids)}


def uninjected_error_metrics(artifacts: list[dict],
                             labels: dict[str, dict]) -> dict[str, Any]:
    """How routing handled extraction errors on documents with no injected defect.

    Injected defects are ones a rule was written to catch. These errors happened on their
    own, so this is the fairer test of whether routing finds a wrong field.
    """
    documents = routed = 0
    passed: list[float] = []
    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label or label.get("defects"):
            continue
        documents += 1
        predicted = _artifact_fields(artifact)
        wrong = artifact.get("doc_type") != label["doc_type"] or any(
            not values_match(s.kind, (predicted.get(s.name) or {}).get("value"),
                             label["fields"].get(s.name)).matched
            for s in spec(label["doc_type"]).fields)
        if not wrong:
            continue
        if artifact.get("requires_review"):
            routed += 1
        else:
            passed.append(float(artifact["document_confidence"]))
    total = routed + len(passed)
    return {
        "documents": documents,
        "with_extraction_error": total,
        "routed_to_review": routed,
        "auto_approved": len(passed),
        "caught_rate": round(routed / total, 4) if total else 0.0,
        "auto_approved_confidence_min": min(passed) if passed else None,
        "auto_approved_confidence_max": max(passed) if passed else None,
    }


def uninjected_error_note(metrics: dict[str, Any]) -> str:
    """The sentence shown beside the injected-defect figures, wherever they appear."""
    e = metrics.get("uninjected_errors")
    if not e:
        return ""
    return (f"Of the {e['documents']} documents with no injected defect, "
            f"{e['with_extraction_error']} had an extraction error; routing caught "
            f"{e['routed_to_review']} and auto-approved {e['auto_approved']} "
            f"({e['caught_rate']:.0%} caught)")


def auto_approval_note(metrics: dict[str, Any]) -> str:
    """The sentence shown beside the auto-approval rate, wherever that rate appears."""
    e = metrics.get("auto_approval_errors")
    if not e:
        return ""
    c = e["causes"]
    parts = []
    if c["placeholder_read_as_name"]:
        parts.append(f'"Not declared" or "Not applicable" read as a name '
                     f'({c["placeholder_read_as_name"]})')
    if c["passport_name_reversed"]:
        parts.append(f'passport names in reversed order ({c["passport_name_reversed"]})')
    if c["other"]:
        parts.append(f'other ({c["other"]})')
    return (f"{e['with_wrong_field']} of {e['auto_approved']} auto-approved documents "
            "contain a wrong field" + (": " + ", ".join(parts) if parts else ""))


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------

def calibration_metrics(
    artifacts: list[dict], labels: dict[str, dict], buckets: Iterable[float],
    *, use: str = "blended",
) -> dict[str, Any]:
    """Accuracy per confidence bucket, plus Expected Calibration Error.

    ``use`` selects which confidence to bucket on: ``blended`` is the score the routing
    threshold actually uses; ``llm`` is the model's own self-report, which is what tells
    you whether that component deserves its weight.
    """
    edges = sorted(set(float(b) for b in buckets))
    if edges[0] > 0.0:
        edges.insert(0, 0.0)
    if edges[-1] < 1.0:
        edges.append(1.0)

    rows: list[dict[str, Any]] = [
        {"lo": edges[i], "hi": edges[i + 1], "n": 0, "correct": 0, "confidence_sum": 0.0}
        for i in range(len(edges) - 1)
    ]

    key = "confidence" if use == "blended" else "llm_confidence"
    graded = 0

    for artifact in artifacts:
        label = labels.get(artifact["doc_id"])
        if not label or artifact.get("doc_type") != label["doc_type"]:
            continue
        gt = label["fields"]
        for f in artifact.get("fields", []):
            want = gt.get(f["name"])
            got = f.get("value")
            # A correctly-empty field has no claim to assess. A field wrongly left blank is
            # graded as wrong, so this count is asserted values plus missed ones.
            if got is None and want is None:
                continue
            result = values_match(f.get("kind", "text"), got, want)
            score = float(f.get(key, 0.0))
            graded += 1
            for i, row in enumerate(rows):
                last = i == len(rows) - 1
                # Half-open buckets except the last, which closes at 1.0 so a perfect
                # confidence of exactly 1.0 is counted rather than silently dropped.
                inside = (row["lo"] <= score <= row["hi"]) if last \
                    else (row["lo"] <= score < row["hi"])
                if inside:
                    row["n"] += 1
                    row["correct"] += result.matched
                    row["confidence_sum"] += score
                    break

    ece = 0.0
    out_rows = []
    for row in rows:
        if row["n"] == 0:
            out_rows.append({**{k: row[k] for k in ("lo", "hi", "n")},
                             "accuracy": None, "mean_confidence": None})
            continue
        accuracy = row["correct"] / row["n"]
        mean_conf = row["confidence_sum"] / row["n"]
        ece += (row["n"] / graded) * abs(accuracy - mean_conf) if graded else 0.0
        out_rows.append({
            "lo": row["lo"], "hi": row["hi"], "n": row["n"],
            "accuracy": round(accuracy, 4), "mean_confidence": round(mean_conf, 4),
        })

    return {
        "signal": use,
        "graded_fields": graded,
        "expected_calibration_error": round(ece, 4),
        "buckets": out_rows,
    }


# ---------------------------------------------------------------------------
# Performance and cost
# ---------------------------------------------------------------------------

def performance_metrics(artifacts: list[dict]) -> dict[str, Any]:
    """Latency and token throughput.

    Model latency is preserved through the response cache, so these figures describe real
    inference even on a cached re-run. Pipeline wall clock is reported only over documents
    that actually ran the model, because a cache hit's wall clock measures a file read.
    """
    model_lat = [float(a.get("model_latency_s") or 0.0) for a in artifacts
                 if (a.get("model_latency_s") or 0) > 0]
    fresh = [a for a in artifacts if not a.get("cache_hit")]
    pipeline_lat = [float(a.get("latency_s") or 0.0) for a in fresh]
    tokens_in = [int(a.get("prompt_tokens") or 0) for a in artifacts]
    tokens_out = [int(a.get("completion_tokens") or 0) for a in artifacts]

    def pct(values: list[float], q: float) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
        return round(ordered[idx], 2)

    total_out = sum(tokens_out)
    total_model_time = sum(model_lat)
    return {
        "documents": len(artifacts),
        "documents_with_fresh_inference": len(fresh),
        "model_latency_s": {
            "mean": round(statistics.fmean(model_lat), 2) if model_lat else None,
            "p50": pct(model_lat, 0.5), "p95": pct(model_lat, 0.95),
            "min": round(min(model_lat), 2) if model_lat else None,
            "max": round(max(model_lat), 2) if model_lat else None,
            "n": len(model_lat),
        },
        "pipeline_latency_s": {
            "mean": round(statistics.fmean(pipeline_lat), 2) if pipeline_lat else None,
            "p95": pct(pipeline_lat, 0.95), "n": len(pipeline_lat),
        },
        "tokens": {
            "mean_in": round(statistics.fmean(tokens_in), 1) if tokens_in else 0,
            "mean_out": round(statistics.fmean(tokens_out), 1) if tokens_out else 0,
            "total_in": sum(tokens_in), "total_out": total_out,
        },
        "generation_tokens_per_s": round(total_out / total_model_time, 2)
        if total_model_time else None,
    }


def cost_metrics(artifacts: list[dict], pricing: dict[str, Any]) -> dict[str, Any]:
    """Actual spend (zero) plus a clearly-labelled derived hosted-equivalent figure."""
    total_in = sum(int(a.get("prompt_tokens") or 0) for a in artifacts)
    total_out = sum(int(a.get("completion_tokens") or 0) for a in artifacts)
    in_rate = float(pricing.get("input_per_mtok", 0.0))
    out_rate = float(pricing.get("output_per_mtok", 0.0))
    derived = total_in / 1e6 * in_rate + total_out / 1e6 * out_rate
    n = max(1, len(artifacts))
    return {
        "api_spend_usd": 0.0,
        "api_spend_note": "All inference ran locally. No API was called and nothing was billed.",
        "derived_hosted_equivalent": {
            "model": pricing.get("model"),
            "input_per_mtok_usd": in_rate,
            "output_per_mtok_usd": out_rate,
            "total_usd": round(derived, 4),
            "per_document_usd": round(derived / n, 5),
            "per_1000_documents_usd": round(derived / n * 1000, 2),
            "basis": (
                "DERIVED ESTIMATE, not incurred spend: measured local token counts "
                "multiplied by published list prices. Shown to size the cost local "
                "inference avoids."
            ),
        },
    }


def baseline_time_estimate(
    artifacts: list[dict], routing: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    """Review-effort comparison. Every input here is an ESTIMATE, and labelled so."""
    manual = float(baseline.get("manual_minutes_per_doc", 0.0))
    assisted = float(baseline.get("assisted_minutes_per_doc", 0.0))
    n = routing.get("total", 0)
    routed = routing.get("routed_to_review", 0)

    manual_total = n * manual
    clauseiq_total = routed * assisted
    saved = manual_total - clauseiq_total
    return {
        "is_estimate": True,
        "label": "ESTIMATE, not a measurement",
        "assumptions": {
            "manual_minutes_per_doc": manual,
            "assisted_minutes_per_doc": assisted,
            "source": baseline.get("source", ""),
        },
        "documents": n,
        "documents_needing_human_attention": routed,
        "manual_review_minutes_total": round(manual_total, 1),
        "clauseiq_review_minutes_total": round(clauseiq_total, 1),
        "minutes_saved": round(saved, 1),
        "reduction_pct": round(saved / manual_total, 4) if manual_total else 0.0,
        "caveat": (
            "Human minutes per document are assumed, not observed: no human was timed "
            "reviewing these documents. Only the share of documents routed to review is "
            "measured. Treat the reduction as the arithmetic consequence of the stated "
            "assumptions, not as an observed productivity result."
        ),
    }
