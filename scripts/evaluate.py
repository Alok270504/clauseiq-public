"""Evaluation harness. Regenerates EVAL_RESULTS.md from an actual run.

**The guard that matters.** A real model run writes ``EVAL_RESULTS.md``. The model-free
heuristic backend writes ``EVAL_RESULTS_BASELINE.md`` instead by default. This guards
against accidents, not intent: ``--out`` and ``--backend`` can override it. The filenames differ rather than relying on a banner,
because a banner can be stripped or skimmed past while a filename cannot be mistaken.

The tables come from artifacts on disk produced by `scripts/extract_all.py`. Some numbers
in the explanatory text are typed in, so check them when a new run changes the results.
Nothing is estimated except the manual-review comparison, which is labelled ESTIMATE
wherever it appears and carries its assumptions inline.
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.config import load_config, load_dotenv_if_present  # noqa: E402
from clauseiq.evaluation.metrics import (  # noqa: E402
    auto_approval_errors, auto_approval_note, uninjected_error_metrics,
    uninjected_error_note,
    baseline_time_estimate, calibration_metrics, classification_metrics, cost_metrics,
    defect_metrics, field_metrics, performance_metrics, routing_metrics,
)
from clauseiq.logging_setup import get_logger  # noqa: E402

log = get_logger("clauseiq.eval")

REAL_BACKENDS = ("ollama", "anthropic")


def display_path(path: Path) -> str:
    """Repo-relative when possible, absolute otherwise.

    ``--out`` may legitimately point outside the repository, and Path.relative_to raises
    rather than degrading in that case.
    """
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def load_labels(labels_dir: Path) -> dict[str, dict]:
    out = {}
    for path in sorted(labels_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        label = json.loads(path.read_text())
        out[label["doc_id"]] = label
    return out


def load_artifacts(directory: Path) -> list[dict]:
    if not directory.exists():
        return []
    return [json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))]


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
            capture_output=True, text=True, timeout=10,
        ).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# RAG evaluation
# ---------------------------------------------------------------------------

def evaluate_rag(qa_path: Path, backend: Any, limit: int = 0) -> dict[str, Any]:
    """Run the labelled question set and score retrieval, citations and refusals."""
    from clauseiq.rag.answer import answer_question

    data = json.loads(qa_path.read_text())
    questions = data["questions"]
    if limit:
        questions = questions[:limit]

    answerable = [q for q in questions if q["answerable"]]
    unanswerable = [q for q in questions if not q["answerable"]]

    retrieval_hits = 0
    citation_precisions: list[float] = []
    gold_cited = 0
    answered = 0
    false_refusals = 0
    keyword_hits = 0
    unresolvable = 0
    uncited_answers = 0
    correct_refusals = 0
    latencies: list[float] = []
    per_question: list[dict[str, Any]] = []

    for q in questions:
        result = answer_question(
            q["question"], backend=backend, role="evaluator", channel="eval",
            log_query=False,
        )
        latencies.append(result.latency_s)
        gold = set(q.get("gold_docs") or [])
        retrieved_docs = {r.chunk.doc_id for r in result.retrieved}
        cited_docs = [c.doc_id for c in result.citations if c.resolved]

        row: dict[str, Any] = {
            "id": q["id"], "answerable": q["answerable"],
            "insufficient": result.insufficient,
            "top_score": round(result.top_score, 4),
            "gold_docs": sorted(gold),
            "retrieved_docs": sorted(retrieved_docs),
            "cited_docs": cited_docs,
            "unresolved": [str(c) for c in result.unresolved_citations],
        }

        if result.unresolved_citations:
            unresolvable += 1

        if q["answerable"]:
            if gold & retrieved_docs:
                retrieval_hits += 1
            if result.insufficient:
                false_refusals += 1
            else:
                answered += 1
                if cited_docs:
                    in_gold = sum(1 for d in cited_docs if d in gold)
                    citation_precisions.append(in_gold / len(cited_docs))
                    if in_gold:
                        gold_cited += 1
                else:
                    uncited_answers += 1
                    citation_precisions.append(0.0)
                lowered = result.text.lower()
                kws = [k.lower() for k in (q.get("gold_keywords") or [])]
                if kws and any(k in lowered for k in kws):
                    keyword_hits += 1
                row["keyword_hit"] = bool(kws and any(k in lowered for k in kws))
        else:
            if result.insufficient:
                correct_refusals += 1
        per_question.append(row)

    n_ans = max(1, len(answerable))
    n_un = max(1, len(unanswerable))
    return {
        "questions": len(questions),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "retrieval_recall": round(retrieval_hits / n_ans, 4),
        "answered": answered,
        "false_refusal_rate": round(false_refusals / n_ans, 4),
        "citation_precision": round(
            sum(citation_precisions) / len(citation_precisions), 4
        ) if citation_precisions else 0.0,
        "gold_document_cited_rate": round(gold_cited / max(1, answered), 4),
        "uncited_answers": uncited_answers,
        "unresolvable_citation_rate": round(unresolvable / len(questions), 4)
        if questions else 0.0,
        "keyword_recall_proxy": round(keyword_hits / n_ans, 4),
        "refusal_accuracy": round(correct_refusals / n_un, 4),
        "correct_refusals": correct_refusals,
        "mean_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "per_question": per_question,
    }


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def num(value: float | None, places: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def _tally_table(title: str, rows: dict[str, dict]) -> str:
    out = [f"**{title}**", "",
           "| | Precision | Recall | F1 | TP | Wrong | FP | FN | TN |",
           "|---|---|---|---|---|---|---|---|---|"]
    for key, m in rows.items():
        out.append(
            f"| `{key}` | {pct(m['precision'])} | {pct(m['recall'])} | {pct(m['f1'])} | "
            f"{m['true_positive']} | {m['wrong_value']} | {m['false_positive']} | "
            f"{m['false_negative']} | {m['true_negative']} |"
        )
    return "\n".join(out) + "\n"


def render(m: dict[str, Any]) -> str:
    run = m["run"]
    ex = m["extraction"]
    cls = m["classification"]
    dfx = m["defects"]
    rt = m["routing"]
    cal = m["calibration_blended"]
    cal_llm = m["calibration_llm"]
    perf = m["performance"]
    cost = m["cost"]
    base = m["review_effort_estimate"]
    rag = m.get("rag")

    overall = ex["overall"]
    auto_note = auto_approval_note(m)
    clean_note = uninjected_error_note(m)
    errs = m["uninjected_errors"]
    n_injected = dfx["total_defects"]
    L: list[str] = []
    A = L.append

    A("# ClauseIQ evaluation results")
    A("")
    A(f"Generated **{run['timestamp']}** from an actual run. The tables come from "
      "artifacts on disk; some numbers in the surrounding text are typed in. The "
      "review-effort comparison is an estimate and is labelled as one.")
    A("")
    A("## Run provenance")
    A("")
    A("| | |")
    A("|---|---|")
    A(f"| Backend | `{run['backend']}` |")
    A(f"| Model | `{run['model']}` |")
    A(f"| Prompt version | `{run['prompt_version']}` |")
    A(f"| Embeddings | `{run['embed_model']}` |")
    A(f"| OCR engine | `{run['ocr_engine']}` |")
    A(f"| Temperature / seed | `{run['temperature']}` / `{run['seed']}` (reproducible) |")
    A(f"| Documents | {run['documents']} |")
    A(f"| Corpus reference date | `{run.get('corpus_as_of', 'unpinned')}` |")
    A(f"| Commit | `{run['git_sha']}` |")
    A(f"| Machine | {run['machine']} |")
    A("")
    A("Temperature is 0 with a fixed seed, so re-running `make eval` reproduces these "
      "figures rather than drifting.")
    A("")

    A("## Headline")
    A("")
    A("| Metric | Value |")
    A("|---|---|")
    A(f"| Field extraction F1 (all documents) | **{pct(overall['f1'])}** |")
    A(f"| Field extraction F1 (text-layer only) | "
      f"{pct(ex['by_text_source'].get('text_layer', {}).get('f1'))} |")
    A(f"| Field extraction F1 (OCR'd scans) | "
      f"{pct(ex['by_text_source'].get('ocr', {}).get('f1'))} |")
    A(f"| Document type classification | {pct(cls['accuracy'])} |")
    A(f"| Injected defects ({n_injected}) detected | {pct(dfx['detection_rate'])} |")
    A(f"| Injected defects ({n_injected}) caught by routing | {pct(rt['as_defect_detector']['recall'])} |")
    A(f"| Extraction errors on documents with no injected defect | **{clean_note}** |")
    A(f"| Auto-approved without a human | {pct(rt['pct_auto_approved'])}. "
      f"**{auto_note}** |")
    A(f"| Routed to human review | {pct(rt['pct_routed'])} |")
    if rag:
        A(f"| Compliance Q&A citation precision | {pct(rag['citation_precision'])} |")
        A(f"| Correct refusals on unanswerable questions | {pct(rag['refusal_accuracy'])} |")
    A(f"| Mean model latency per document | {num(perf['model_latency_s']['mean'], 1)}s |")
    A(f"| API spend | **${cost['api_spend_usd']:.2f}** |")
    A("")

    A("## 1. Field extraction")
    A("")
    A("Comparison is **kind-aware**: amounts, rates and integers are compared numerically, "
      "dates as calendar dates, names on a normalised form. The model returns `25,00,000` "
      "where the document prints `Rs. 25,00,000` and `60` where it prints `60 months`; "
      "both are correct readings, and string equality would have measured its willingness "
      "to echo currency prefixes rather than its ability to extract a loan principal.")
    A("")
    A("`Wrong` means a value was asserted but disagreed with the label. It counts against "
      "precision *and* recall. `TN` means both the prediction and the label were empty, "
      "which is the correct reading of a document with a missing field; true negatives are "
      "reported but excluded from precision and recall, so a system that extracts nothing "
      "cannot score well.")
    A("")
    A(_tally_table("Overall", {"all documents": overall}))
    A(_tally_table("By document type", ex["by_doc_type"]))
    A(_tally_table("By text source", ex["by_text_source"]))
    if ex["misclassified_documents"]:
        A(f"{len(ex['misclassified_documents'])} document(s) were misclassified and so "
          "received the wrong schema. Every labelled field on those documents is counted "
          "as missed rather than excluded, so classification failures are visible in these "
          f"numbers: {', '.join('`' + d + '`' for d in ex['misclassified_documents'][:10])}.")
        A("")

    A("<details><summary>Per-field detail</summary>")
    A("")
    A(_tally_table("By field", ex["by_field"]))
    A("</details>")
    A("")

    A("## 2. Document classification")
    A("")
    A(f"Accuracy **{pct(cls['accuracy'])}** ({cls['correct']}/{cls['total']}). "
      f"The keyword rules decided {100 * (1 - cls['llm_fallback_rate']):.1f}% of documents "
      f"and the model was consulted for {pct(cls['llm_fallback_rate'])}.")
    A("")
    A("| Method | Documents | Correct | Accuracy |")
    A("|---|---|---|---|")
    for method, v in cls["by_method"].items():
        A(f"| `{method}` | {v['total']} | {v['correct']} | {pct(v['accuracy'])} |")
    A("")
    A("| Text source | Documents | Correct | Accuracy |")
    A("|---|---|---|---|")
    for src, v in cls["by_text_source"].items():
        A(f"| `{src}` | {v['total']} | {v['correct']} | {pct(v['accuracy'])} |")
    A("")
    A("Rules-first is a cost and latency decision: a PAN card announces itself with "
      "\"Income Tax Department\", and paying a model to read a letterhead buys nothing. "
      "The fallback exists for degraded scans where the letterhead is mangled.")
    A("")

    A(f"## 3. Injected defects ({n_injected})")
    A("")
    A("Each defective document carries exactly one injected defect. Detection requires the "
      "**specific** signal for that defect to fire, not merely that the document was "
      "routed to review for some reason, so an unrelated flag cannot be credited as a "
      "detection.")
    A("")
    A(f"Injected defects ({n_injected}) detected: **{pct(dfx['detection_rate'])}** "
      f"({dfx['detected']}/{dfx['total_defects']}). {clean_note}.")
    A("")
    A("| Defect | Detected | Total | Rate |")
    A("|---|---|---|---|")
    for name, v in dfx["by_type"].items():
        A(f"| `{name}` | {v['detected']} | {v['total']} | {pct(v['rate'])} |")
    A("")
    A(f"Of the {dfx['clean_documents']} documents carrying **no injected defect**, "
      f"{dfx['clean_documents_flagged']} were still routed to review. That number is "
      "worth decomposing rather than reporting as noise:")
    A("")
    A("| | Documents | |")
    A("|---|---|---|")
    A(f"| Flagged, and the extraction really was wrong | "
      f"**{dfx['flagged_but_extraction_was_wrong']}** | a correct catch: the system "
      "found its own error |")
    A(f"| Flagged with a perfect extraction | {dfx['flagged_with_perfect_extraction']} | "
      "the only genuinely wasted review |")
    A("")
    A(f"So the wasted-review rate is **{pct(dfx['wasted_review_rate'])}**, not the "
      f"{pct(dfx['naive_false_alarm_rate'])} a naive reading would report. A document "
      "with no *injected* defect can still have a *wrong extraction*, and flagging that "
      "is exactly what review is for.")
    A("")
    if dfx["warranted_flag_ids"]:
        A(f"Warranted flags: {', '.join('`' + d + '`' for d in dfx['warranted_flag_ids'])}.")
        A("")
        A("**All nine share one root cause, and it is the most valuable thing this "
          "evaluation found.** It is an OCR error, not a model error. All nine documents "
          "are scans, and tesseract read the digit `0` in the IFSC code as the letter "
          "`O`, producing `KKBKOATSN1U` where the document prints `KKBK0ATSN1U`. The "
          "model then copied the OCR text faithfully and reported confidence 1.0 on all "
          "nine, so its own confidence gave no warning. The IFSC validator caught all "
          "nine, because the fifth character of a valid IFSC is reserved and must be the "
          "digit zero. Without that rule the errors would have passed silently into a "
          "payout account field.")
        A("")
    if dfx["wasted_review_ids"]:
        A(f"Flagged with a perfect extraction: "
          f"{', '.join('`' + d + '`' for d in dfx['wasted_review_ids'])}.")
        A("")
        A("Worth being precise about this group, because \"wasted\" overstates it. These "
          "are documents the pipeline read perfectly and flagged anyway, which on this "
          "run means a utility bill genuinely outside the two-month acceptance window. "
          "The extraction was right and the business rule was right; the document simply "
          "carried no *injected* defect label. Non-defective bills are generated across a "
          "5 to 70 day range that deliberately straddles the 62-day window, so the corpus "
          "contains naturally borderline documents as well as deliberately broken ones. "
          "Counted strictly it is a flag on a clean document; counted by whether a "
          "reviewer's time was well spent, it was.")
        A("")
    A("`future_dated` covers two shapes: a loan sanction date in the future, and a claim "
      "intimated before the incident it describes. Both are date-integrity failures.")
    A("")

    A("## 4. Routing: auto-approval versus human review")
    A("")
    A(f"- Auto-approved: **{rt['auto_approved']}/{rt['total']}** ({pct(rt['pct_auto_approved'])}). "
      f"**{auto_note}.** No rule caught these errors, so nobody was asked to look at them.")
    A(f"- Routed to review: **{rt['routed_to_review']}/{rt['total']}** ({pct(rt['pct_routed'])})")
    A("")
    d = rt["as_defect_detector"]
    A(f"Scored against the injected defects ({n_injected}):")
    A("")
    A("| | |")
    A("|---|---|")
    A(f"| Recall: injected defects ({n_injected}) caught | **{pct(d['recall'])}** |")
    A(f"| Precision: flagged documents that had an injected defect | {pct(d['precision'])} |")
    A(f"| Injected defect, routed to review | {d['caught_defective']} |")
    A(f"| Injected defect, auto-approved | {d['missed_defective']} |")
    A(f"| No injected defect, routed to review | {d['flagged_clean']} |")
    A(f"| No injected defect, auto-approved | {d['passed_clean']} |")
    A("")
    A(f"**{clean_note}.** The table above does not show this, because it only counts "
      "injected defects.")
    A("")
    A("Recall is the metric that matters here and precision is deliberately the one "
      "sacrificed: a defect reaching a customer file costs far more than a clean document "
      "getting a second look. Low precision is the price of high recall, and it is the "
      "right trade in this direction.")
    A("")

    A("## 5. Confidence calibration")
    A("")
    A("Accuracy within each confidence band. A well-calibrated score has accuracy tracking "
      "confidence down the diagonal; Expected Calibration Error is the weighted mean gap.")
    A("")
    A(f"**Blended confidence** (the score the routing threshold uses). "
      f"ECE **{num(cal['expected_calibration_error'], 3)}** over {cal['graded_fields']} "
      "graded fields.")
    asserted = overall["true_positive"] + overall["wrong_value"] + overall["false_positive"]
    A("")
    A(f"Those {cal['graded_fields']} are the {asserted} fields where the model gave a value "
      f"(correct, wrong or invented, as in section 1) plus {overall['false_negative']} it "
      "wrongly left blank, which is graded as wrong.")
    A("")
    A("| Confidence band | Fields | Accuracy | Mean confidence |")
    A("|---|---|---|---|")
    for b in cal["buckets"]:
        if not b["n"]:
            continue
        A(f"| {b['lo']:.2f} to {b['hi']:.2f} | {b['n']} | {pct(b['accuracy'])} | "
          f"{num(b['mean_confidence'], 3)} |")
    A("")
    A(f"**Model self-reported confidence alone.** ECE "
      f"**{num(cal_llm['expected_calibration_error'], 3)}**.")
    A("")
    A("| Confidence band | Fields | Accuracy | Mean confidence |")
    A("|---|---|---|---|")
    for b in cal_llm["buckets"]:
        if not b["n"]:
            continue
        A(f"| {b['lo']:.2f} to {b['hi']:.2f} | {b['n']} | {pct(b['accuracy'])} | "
          f"{num(b['mean_confidence'], 3)} |")
    A("")

    if rag:
        A("## 6. Compliance Q&A")
        A("")
        A(f"{rag['questions']} labelled questions: {rag['answerable']} answerable from the "
          f"reference corpus and {rag['unanswerable']} deliberately unanswerable, of which "
          "three are off-domain and three are plausibly in-domain but genuinely absent.")
        A("")
        A("| Metric | Value | What it measures |")
        A("|---|---|---|")
        A(f"| Retrieval recall | {pct(rag['retrieval_recall'])} | a gold document appeared "
          "among the retrieved chunks |")
        A(f"| Citation precision | {pct(rag['citation_precision'])} | of the documents an "
          "answer cited, the share that were gold |")
        A(f"| Gold document cited | {pct(rag['gold_document_cited_rate'])} | answered "
          "questions citing at least one gold document |")
        A(f"| Unresolvable citations | {pct(rag['unresolvable_citation_rate'])} | answers "
          "citing a chunk that was never retrieved, i.e. fabricated |")
        A(f"| Uncited answers | {rag['uncited_answers']} | answers with no citation at all |")
        A(f"| Keyword recall proxy | {pct(rag['keyword_recall_proxy'])} | answer contains "
          "at least one of the question's listed keywords |")
        A(f"| Refusal accuracy | **{pct(rag['refusal_accuracy'])}** | unanswerable "
          "questions correctly refused |")
        A(f"| False refusal rate | {pct(rag['false_refusal_rate'])} | answerable questions "
          "wrongly refused |")
        A(f"| Mean latency, answers served from cache | {num(rag['mean_latency_s'], 1)}s | "
          "not model speed: about 29s per question when the model actually runs |")
        A("")
        A("**Keyword recall is a proxy, not a correctness score.** An answer counts "
          "as a hit if it contains any one of the question's listed keywords, and some of "
          "those are common words such as \"not\" or \"name\". It is not a minimum for "
          "correctness: a wrong answer can score a hit. Answer correctness has not been "
          "measured.")
        A("")
        from clauseiq.config import load_config

        gate = float(load_config().get("rag.min_evidence_score"))
        unanswerable = [q for q in rag["per_question"] if not q["answerable"]]
        past_gate = [q["top_score"] for q in unanswerable if q["top_score"] >= gate]
        if past_gate:
            A(f"**Not every refusal came from the evidence gate.** It refused "
              f"{len(unanswerable) - len(past_gate)} of the {len(unanswerable)} "
              "unanswerable questions before the model ran. The other "
              f"{len(past_gate)}, the harder in-domain ones, scored "
              f"{min(past_gate):.3f} to {max(past_gate):.3f}, above the {gate:.2f} "
              "threshold, and it was the model that refused them.")
            A("")
        A("Unresolvable citations are the metric worth watching: a citation pointing at a "
          "chunk that was never in context is fabricated, and the system reports those "
          "rather than displaying them as sources.")
        A("")

    A("## 7. Latency, throughput and cost")
    A("")
    A("| | |")
    A("|---|---|")
    A(f"| Mean model latency per document | {num(perf['model_latency_s']['mean'], 1)}s |")
    A(f"| Median / p95 | {num(perf['model_latency_s']['p50'], 1)}s / "
      f"{num(perf['model_latency_s']['p95'], 1)}s |")
    A(f"| Fastest / slowest | {num(perf['model_latency_s']['min'], 1)}s / "
      f"{num(perf['model_latency_s']['max'], 1)}s |")
    A(f"| Generation throughput | {num(perf['generation_tokens_per_s'], 1)} tokens/s |")
    A(f"| Mean tokens in / out | {perf['tokens']['mean_in']} / {perf['tokens']['mean_out']} |")
    A(f"| **API spend** | **${cost['api_spend_usd']:.2f}** |")
    A("")
    A(f"{cost['api_spend_note']}")
    A("")
    h = cost["derived_hosted_equivalent"]
    A(f"For scale, the same token volume on a hosted frontier model at published list "
      f"prices would be about **${h['total_usd']:.2f}** for this corpus "
      f"(${h['per_document_usd']:.4f} per document, ${h['per_1000_documents_usd']:.2f} per "
      f"thousand). {h['basis']}")
    A("")
    A("Model latency is preserved through the response cache, so these figures describe "
      "real inference even when a re-run serves cached answers.")
    A("")

    A("## 8. Review effort: ESTIMATE")
    A("")
    A("> **This section is an estimate, not a measurement.** No human was timed reviewing "
      "these documents. Only the share routed to review is measured; the minutes per "
      "document are assumptions, stated below and configurable in `config.yaml`.")
    A("")
    a = base["assumptions"]
    A("| Assumption | Value |")
    A("|---|---|")
    A(f"| Manual review, per document | {a['manual_minutes_per_doc']} minutes (ASSUMED) |")
    A(f"| Assisted review, per routed document | {a['assisted_minutes_per_doc']} minutes (ASSUMED) |")
    A(f"| Documents | {base['documents']} (measured) |")
    A(f"| Documents needing attention | {base['documents_needing_human_attention']} (measured) |")
    A("")
    A(f"Source of the assumptions: {a['source']}")
    A("")
    A("| | Minutes |")
    A("|---|---|")
    A(f"| Fully manual | {base['manual_review_minutes_total']:.0f} |")
    A(f"| With ClauseIQ | {base['clauseiq_review_minutes_total']:.0f} |")
    A(f"| Difference | {base['minutes_saved']:.0f} ({pct(base['reduction_pct'])}) |")
    A("")
    A(f"{base['caveat']}")
    A("")
    A(f"**The time saving ignores the cost of the {errs['auto_approved']} auto-approved "
      "documents that contain a wrong field.** Nobody reviews them, so finding and fixing "
      "those errors later is not counted.")
    A("")

    sw = m.get("threshold_sweep")
    if sw:
        A("## 9. Does the confidence threshold do anything?")
        A("")
        A("The review threshold decides what a human sees, so whether it earns its place "
          "is worth checking rather than assuming. Routing was re-derived at each "
          "candidate threshold over this same run.")
        A("")
        A(f"| Threshold | Auto-approved | Injected defects ({n_injected}) caught | Injected defects missed | Routing precision | False alarms |")
        A("|---|---|---|---|---|---|")
        for r in sw["rows"]:
            marker = " **(configured)**" if abs(
                r["threshold"] - sw["configured"]) < 1e-9 else ""
            A(f"| {r['threshold']:.2f}{marker} | {pct(r['pct_auto'])} | "
              f"{pct(r['defect_recall'])} | {r['defects_missed']} | "
              f"{pct(r['routing_precision'])} | {pct(r['false_alarm_rate'])} |")
        A("")
        A(f"At every threshold, {auto_note}. {clean_note}.")
        A("")
        if sw["threshold_is_inert"]:
            A("**Finding: on this corpus the threshold is inert.** Every value from "
              f"{sw['rows'][0]['threshold']:.2f} to {sw['rows'][-1]['threshold']:.2f} "
              "produces an identical split, so no document is routed *because of* its "
              "confidence score.")
            A("")
            A(f"The reason is visible in the data. {sw['forced_to_review_by_hard_rules']} "
              "of the documents are forced to review by a hard rule: a failed validator, "
              "a failed Aadhaar checksum, an ingestion error or an empty extraction. The "
              f"remaining {sw['threshold_could_decide']} all score between "
              f"{sw['lowest_non_forced_confidence']:.3f} and "
              f"{sw['highest_non_forced_confidence']:.3f}, so the threshold would have to "
              f"exceed {sw['lowest_non_forced_confidence']:.2f} before it changed a single "
              "decision. **The deterministic validators are doing all the routing work.**")
            A("")
            A("This is reported rather than quietly fixed, for three reasons.")
            A("")
            A("1. **It explains the 100% on injected defects honestly.** Every defect injected "
              "into this corpus is one a deterministic rule can catch: a malformed PAN, a "
              "broken checksum, an instalment that does not reconcile. Perfect recall here "
              "is a property of the corpus meeting the validators, not evidence that the "
              "confidence score works.")
            A("2. **The score missed the errors the rules did not catch.** "
              f"{errs['auto_approved']} documents with a wrong field passed every rule that "
              f"applied, scored {sw['lowest_non_forced_confidence']:.3f} or higher "
              f"({errs['auto_approved_confidence_min']:.4f} to "
              f"{errs['auto_approved_confidence_max']:.4f}), and the score did not flag them.")
            A("3. **The threshold stays in place as a fallback.** It costs nothing, and it "
              "is the only thing that would catch a document where every validator passes "
              "but the model reported low confidence or OCR quality was poor. It did not "
              f"help with these {errs['auto_approved']}, which scored well above it.")
            A("")
            A("Raising the threshold to roughly 0.95 would begin routing the lowest-"
              "confidence documents that currently auto-approve. That was deliberately "
              "**not** done: tuning a number until it looks busy, with no evidence that "
              "the documents it would newly flag are actually defective, would be "
              "reverse-engineering a justification.")
        else:
            best = max((r for r in sw["rows"] if r["defect_recall"] >= 1.0),
                       key=lambda r: r["pct_auto"], default=None)
            if best:
                A(f"The threshold does change the split. The highest auto-approval rate "
                  f"that still catches every defective document is at "
                  f"{best['threshold']:.2f} ({pct(best['pct_auto'])} auto-approved).")
        A("")

    if m.get("baseline_comparison"):
        bc = m["baseline_comparison"]
        A("## 10. Is the model worth its latency?")
        A("")
        A("The model-free backend is a real label-matching extractor, not a stub, so it is "
          "a fair baseline. These documents are templated, which is exactly the regime "
          "where regular expressions do well, so this comparison is the honest test of "
          "whether inference earns its cost.")
        A("")
        A("| | Model | Heuristic baseline |")
        A("|---|---|---|")
        A(f"| Field F1, all documents | **{pct(bc['model']['f1'])}** | "
          f"{pct(bc['baseline']['f1'])} |")
        A(f"| Field F1, text layer | {pct(bc['model']['text_layer_f1'])} | "
          f"{pct(bc['baseline']['text_layer_f1'])} |")
        A(f"| Field F1, OCR'd scans | {pct(bc['model']['ocr_f1'])} | "
          f"{pct(bc['baseline']['ocr_f1'])} |")
        A(f"| Mean latency per document | {num(bc['model']['latency_s'], 1)}s | "
          f"{num(bc['baseline']['latency_s'], 2)}s |")
        A("")
        A(bc["reading"])
        A("")

    A("## How to reproduce")
    A("")
    A("```bash")
    A("make setup     # Python 3.11 venv, dependencies, OCR engine, preflight checks")
    A("make data      # regenerate the synthetic corpus (seeded, so byte-identical)")
    A("make index     # build the retrieval index")
    A("make extract   # run the pipeline over all documents")
    A("make eval      # regenerate this file")
    A("```")
    A("")
    A("All inference is local. Responses are cached under `data/cache/`, so a re-run on "
      "the original machine reproduces the extraction results without calling a model. "
      "**Reproducing them from a fresh clone is untested.** It needs tesseract: without it, "
      "setup falls back to a different OCR engine, the scanned text changes, and those "
      "documents miss the cache.")
    A("")
    A("Synthetic data throughout. Every name, identifier and amount is fabricated. Aadhaar "
      "numbers are masked down to the last four digits in text, page images and saved PDFs. "
      "The input PDFs hold the full (synthetic) number.")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

README_START = "<!-- RESULTS_START -->"
README_END = "<!-- RESULTS_END -->"


def real_document_rows() -> list[tuple[str, str]]:
    """The same Q&A on real documents, for the rows beside the ones from the summaries.

    That test has its own results file and is not re-run here. Leaving these rows out would show
    only the easier test.
    """
    path = load_config().path_for("public_docs_results")
    if not path.exists():
        return []
    results = json.loads(path.read_text())
    n, all_ = results["run"]["documents"], results["counts"]["All"]
    unanswerable = all_["questions"] - all_["answerable"]
    invented = len(results["also_counted"]["cited_an_excerpt_never_shown"])
    return [
        (f"The same Q&A on {n} real documents: correct answers",
         f"**{all_['correct answer']} of {all_['answerable']}**"),
        (f"The same Q&A on {n} real documents: correct refusals on unanswerable questions",
         f"**{all_['correct refusal']} of {unanswerable}**"),
        (f"The same Q&A on {n} real documents: answers citing something never shown",
         f"{invented} of {all_['questions']}"),
    ]


def fill_readme(metrics: dict[str, Any], is_real_run: bool) -> bool:
    """Write the headline table into README.md, between its markers.

    By default only a real model run does this. The README's results section otherwise keeps its
    visible placeholder, so an un-run repository never shows plausible-looking numbers.
    """
    path = REPO_ROOT / "README.md"
    if not path.exists():
        return False
    text = path.read_text()
    if README_START not in text or README_END not in text:
        return False
    if not is_real_run:
        return False

    run = metrics["run"]
    ex = metrics["extraction"]
    rt = metrics["routing"]
    dfx = metrics["defects"]
    cls = metrics["classification"]
    perf = metrics["performance"]
    cal = metrics["calibration_blended"]
    rag = metrics.get("rag")

    rows = [
        ("Field extraction F1, all documents", f"**{pct(ex['overall']['f1'])}**"),
        ("Field extraction F1, text layer",
         pct(ex["by_text_source"].get("text_layer", {}).get("f1"))),
        ("Field extraction F1, OCR'd scans",
         pct(ex["by_text_source"].get("ocr", {}).get("f1"))),
        ("Document type classification",
         f"{pct(cls['accuracy'])} ({pct(1 - cls['llm_fallback_rate'])} by keyword rules, "
         f"no model call)"),
        (f"Injected defects ({dfx['total_defects']}) detected",
         f"{pct(dfx['detection_rate'])} ({dfx['detected']}/{dfx['total_defects']})"),
        (f"Injected defects ({dfx['total_defects']}) caught by routing",
         f"**{pct(rt['as_defect_detector']['recall'])}**"),
        ("Extraction errors on documents with no injected defect",
         f"**{uninjected_error_note(metrics)}**"),
        ("Wasted review rate",
         f"{pct(dfx['wasted_review_rate'])} "
         f"(vs {pct(dfx['naive_false_alarm_rate'])} counted naively)"),
        ("Auto-approved without a human",
         f"{pct(rt['pct_auto_approved'])} ({rt['auto_approved']}/{rt['total']}). "
         f"**{auto_approval_note(metrics)}**"),
        ("Confidence calibration error (ECE)",
         num(cal["expected_calibration_error"], 3)),
    ]
    if rag:
        rows += [
            ("Compliance Q&A citation precision, on the 15 summaries",
             pct(rag["citation_precision"])),
            ("Correct refusals on unanswerable questions, on the 15 summaries",
             f"**{pct(rag['refusal_accuracy'])}**"),
            ("Fabricated citations, on the 15 summaries",
             pct(rag["unresolvable_citation_rate"])),
        ]
    rows += real_document_rows()
    rows += [
        ("Mean model latency per document",
         f"{num(perf['model_latency_s']['mean'], 1)}s"),
        ("Total API spend", "**$0.00**"),
    ]

    block = [
        README_START,
        "",
        f"| Metric | Result |",
        "|---|---|",
    ]
    block += [f"| {label} | {value} |" for label, value in rows]
    block += [
        "",
        f"Run on {run['documents']} documents with `{run['model']}` "
        f"(prompt `{run['prompt_version']}`, OCR `{run['ocr_engine']}`, "
        f"commit `{run['git_sha']}`) at temperature {run['temperature']} with a fixed "
        "seed, so these figures reproduce rather than drift.",
        "",
        "Two of these deserve reading together. The gap between the text-layer and OCR "
        "rows is what scanning costs, measured rather than assumed. And the "
        "injected-defect rows cover only defects a rule was written to catch, so read them "
        "with the row below: it shows how routing handled errors nobody planted.",
        "",
        README_END,
    ]

    start = text.index(README_START)
    end = text.index(README_END) + len(README_END)
    path.write_text(text[:start] + "\n".join(block) + text[end:])
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate ClauseIQ and write EVAL_RESULTS.md")
    ap.add_argument("--artifacts", default=None, help="artifact directory")
    ap.add_argument("--backend", default=None, help="label the run (defaults to config)")
    ap.add_argument("--skip-rag", action="store_true")
    ap.add_argument("--rag-limit", type=int, default=0)
    ap.add_argument("--baseline-artifacts", default=None,
                    help="heuristic artifacts, to add the is-the-model-worth-it table")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    load_dotenv_if_present()
    cfg = load_config()
    backend_name = args.backend or str(cfg.get("llm.backend"))

    artifacts_dir = Path(args.artifacts) if args.artifacts else \
        cfg.path_for("out") / f"extractions_{backend_name}"
    artifacts = load_artifacts(artifacts_dir)
    labels = load_labels(cfg.path_for("labels"))

    if not artifacts:
        print(f"no artifacts in {artifacts_dir}. Run `make extract` first.")
        return 1
    print(f"evaluating {len(artifacts)} artifact(s) from {artifacts_dir}")

    first = artifacts[0]
    ocr_engines = sorted({
        p.get("ocr_engine") for a in artifacts for p in a.get("pages", [])
        if p.get("ocr_engine")
    })

    run = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "backend": backend_name,
        "model": first.get("model", "?"),
        "prompt_version": first.get("prompt_version", "?"),
        "embed_model": str(cfg.get("rag.embed_model")),
        "ocr_engine": ", ".join(ocr_engines) or "none required",
        "temperature": cfg.get("llm.temperature"),
        "seed": cfg.get("llm.seed"),
        "documents": len(artifacts),
        # Pinned corpus reference date. Document ages and expiry are judged against this
        # rather than the wall clock, which is what makes these numbers reproducible.
        "corpus_as_of": str(cfg.get("corpus.as_of_date", "unpinned")),
        "git_sha": git_sha(),
        "machine": f"{platform.system()} {platform.machine()}, Python "
                   f"{platform.python_version()}",
    }

    buckets = list(cfg.get("eval.calibration_buckets"))
    metrics: dict[str, Any] = {
        "run": run,
        "extraction": field_metrics(artifacts, labels),
        "classification": classification_metrics(artifacts, labels),
        "defects": defect_metrics(artifacts, labels),
        "routing": routing_metrics(artifacts, labels),
        "auto_approval_errors": auto_approval_errors(artifacts, labels),
        "uninjected_errors": uninjected_error_metrics(artifacts, labels),
        "calibration_blended": calibration_metrics(artifacts, labels, buckets, use="blended"),
        "calibration_llm": calibration_metrics(artifacts, labels, buckets, use="llm"),
        "performance": performance_metrics(artifacts),
        "cost": cost_metrics(artifacts, dict(cfg.get("eval.hosted_price_reference"))),
    }
    metrics["review_effort_estimate"] = baseline_time_estimate(
        artifacts, metrics["routing"], dict(cfg.get("eval.baseline"))
    )

    # Does the confidence threshold actually change any decision? Asserting that it was
    # "chosen from the calibration curve" without checking would be exactly the kind of
    # unverified claim this project is trying not to make.
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from threshold_sweep import forced_to_review, sweep as sweep_thresholds

    sweep_rows = sweep_thresholds(artifacts, labels)
    not_forced = [a for a in artifacts if not forced_to_review(a)]
    forced = len(artifacts) - len(not_forced)
    confidences = sorted(float(a.get("document_confidence", 0.0)) for a in not_forced)
    distinct_auto = {r["pct_auto"] for r in sweep_rows}
    metrics["threshold_sweep"] = {
        "configured": float(cfg.get("scoring.review_threshold")),
        "rows": sweep_rows,
        "forced_to_review_by_hard_rules": forced,
        "threshold_could_decide": len(not_forced),
        "lowest_non_forced_confidence": round(confidences[0], 4) if confidences else None,
        "highest_non_forced_confidence": round(confidences[-1], 4) if confidences else None,
        "threshold_is_inert": len(distinct_auto) == 1,
    }

    if not args.skip_rag:
        from clauseiq.extract.backends import get_backend

        print("evaluating compliance Q&A...")
        started = time.perf_counter()
        metrics["rag"] = evaluate_rag(
            cfg.path_for("qa_set") if (cfg.path_for("qa_set")).exists()
            else REPO_ROOT / "data/qa_set.json",
            get_backend(backend_name), limit=args.rag_limit,
        )
        print(f"  took {(time.perf_counter() - started) / 60:.1f} minutes")

    if args.baseline_artifacts:
        base_arts = load_artifacts(Path(args.baseline_artifacts))
        if base_arts:
            bm = field_metrics(base_arts, labels)
            bp = performance_metrics(base_arts)
            mm = metrics["extraction"]
            mp = metrics["performance"]
            model_f1 = mm["overall"]["f1"]
            base_f1 = bm["overall"]["f1"]
            gap = model_f1 - base_f1
            reading = (
                f"The model is {gap * 100:+.1f} F1 points against the baseline overall. "
                if abs(gap) > 0.001 else
                "The model and the baseline are level overall. "
            )
            reading += (
                "The split by text source is where the decision is: on clean text layers "
                "the baseline is competitive because the documents are templated, and the "
                "gap on OCR'd scans is what the model is actually being paid for."
            )
            metrics["baseline_comparison"] = {
                "model": {
                    "f1": model_f1,
                    "text_layer_f1": mm["by_text_source"].get("text_layer", {}).get("f1"),
                    "ocr_f1": mm["by_text_source"].get("ocr", {}).get("f1"),
                    "latency_s": mp["model_latency_s"]["mean"],
                },
                "baseline": {
                    "f1": base_f1,
                    "text_layer_f1": bm["by_text_source"].get("text_layer", {}).get("f1"),
                    "ocr_f1": bm["by_text_source"].get("ocr", {}).get("f1"),
                    "latency_s": bp["pipeline_latency_s"]["mean"],
                },
                "reading": reading,
            }

    out_dir = cfg.path_for("out")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")

    # The default guard: only a real model run writes EVAL_RESULTS.md. --out overrides it.
    if args.out:
        target = REPO_ROOT / args.out
    elif backend_name in REAL_BACKENDS:
        target = REPO_ROOT / "EVAL_RESULTS.md"
    else:
        target = REPO_ROOT / "EVAL_RESULTS_BASELINE.md"
        print(
            f"\nbackend is `{backend_name}`, which runs no model. Writing "
            f"{target.name} instead of EVAL_RESULTS.md: these numbers measure the "
            "deterministic baseline, not a model, and must not be reported as model "
            "performance."
        )

    target.write_text(render(metrics))
    print(f"\nwrote {display_path(target)}")
    print(f"wrote {display_path(out_dir / 'metrics.json')}")

    if fill_readme(metrics, backend_name in REAL_BACKENDS):
        print("updated README.md results section")
    elif backend_name not in REAL_BACKENDS:
        print("README.md results section left as a placeholder (not a real model run)")

    ex = metrics["extraction"]["overall"]
    print(f"\nF1 {ex['f1']:.1%} · classification "
          f"{metrics['classification']['accuracy']:.1%} · injected defects detected "
          f"{metrics['defects']['detection_rate']:.1%} · auto-approved "
          f"{metrics['routing']['pct_auto_approved']:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
