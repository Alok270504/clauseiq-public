"""Metrics dashboard: what the last evaluation run measured."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import streamlit as st

from _shared import demo_notice, get_api, page_header

st.set_page_config(page_title="Metrics", page_icon=":material/analytics:", layout="wide")
page_header(
    "Metrics",
    "Tables and headline figures are read from the last evaluation run. Some explanatory "
    "text is fixed.",
)

demo_notice(compact=True)

m = get_api().metrics()
if m is None:
    st.warning(
        "No evaluation run found. Produce one with:\n\n"
        "```bash\nmake extract\nmake eval\n```"
    )
    st.stop()
run = m["run"]

st.caption(
    f"Run {run['timestamp']} · backend `{run['backend']}` · model `{run['model']}` · "
    f"prompt `{run['prompt_version']}` · OCR `{run['ocr_engine']}` · "
    f"commit `{run['git_sha']}` · {run['documents']} documents"
)

ex = m["extraction"]["overall"]
rt = m["routing"]
dfx = m["defects"]
cls = m["classification"]

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Field F1", f"{ex['f1']:.1%}")
k2.metric("Classification", f"{cls['accuracy']:.1%}")
k3.metric(f"Injected defects ({dfx['total_defects']})", f"{dfx['detection_rate']:.1%}")
k4.metric("Auto-approved", f"{rt['pct_auto_approved']:.1%}")
k5.metric("API spend", f"${m['cost']['api_spend_usd']:.2f}")

from clauseiq.evaluation.metrics import auto_approval_note, uninjected_error_note  # noqa: E402

auto_note = auto_approval_note(m)
clean_note = uninjected_error_note(m)
errs = m.get("uninjected_errors")
if auto_note:
    st.warning(f"**{clean_note}.**\n\n**{auto_note}.**", icon=":material/warning:")

tabs = st.tabs([
    "Extraction", "Routing & defects", "Calibration", "Compliance Q&A",
    "Latency & cost", "Review effort",
])

with tabs[0]:
    st.subheader("Field extraction")
    st.caption(
        "Comparison is kind-aware: amounts and rates numerically, dates as calendar "
        "dates, names on a normalised form. `wrong_value` counts against precision and "
        "recall both."
    )
    st.markdown("**By document type**")
    st.dataframe(
        pd.DataFrame(m["extraction"]["by_doc_type"]).T.assign(
            precision=lambda d: (d["precision"] * 100).round(1),
            recall=lambda d: (d["recall"] * 100).round(1),
            f1=lambda d: (d["f1"] * 100).round(1),
        ),
        use_container_width=True,
    )
    st.markdown("**By text source** — the gap here is what OCR costs.")
    st.dataframe(
        pd.DataFrame(m["extraction"]["by_text_source"]).T.assign(
            precision=lambda d: (d["precision"] * 100).round(1),
            recall=lambda d: (d["recall"] * 100).round(1),
            f1=lambda d: (d["f1"] * 100).round(1),
        ),
        use_container_width=True,
    )
    with st.expander("Per-field detail"):
        st.dataframe(pd.DataFrame(m["extraction"]["by_field"]).T, use_container_width=True)

with tabs[1]:
    st.subheader("Routing")
    c1, c2 = st.columns(2)
    c1.metric("Auto-approved", f"{rt['auto_approved']}/{rt['total']}")
    c2.metric("Routed to review", f"{rt['routed_to_review']}/{rt['total']}")
    if auto_note:
        st.caption(f"{auto_note}. No rule caught these errors.")
    d = rt["as_defect_detector"]
    st.markdown(f"**Routing scored against the injected defects ({dfx['total_defects']})**")
    st.caption(
        "Recall is the metric that matters and precision is the one deliberately "
        "sacrificed: a defect reaching a customer file costs more than a clean document "
        "getting a second look."
        + (f" These figures count only injected defects. {clean_note}." if clean_note else "")
    )
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Recall", f"{d['recall']:.1%}")
    r2.metric("Precision", f"{d['precision']:.1%}")
    r3.metric("Injected defects missed", d["missed_defective"])
    r4.metric("No injected defect, flagged", d["flagged_clean"])

    st.subheader(f"Injected defects ({dfx['total_defects']}) by type")
    rows = [
        {"defect": k, "detected": v["detected"], "total": v["total"],
         "rate %": round(v["rate"] * 100, 1)}
        for k, v in dfx["by_type"].items()
    ]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption(
        "Detection requires the specific signal for that defect to fire, not merely that "
        "the document was flagged for some reason."
    )

    st.subheader("Flags on documents with no injected defect")
    st.caption(
        "Reporting these as noise would understate the system. A document can carry no "
        "injected defect while its extraction is wrong, and flagging that is exactly what "
        "review is for."
    )
    f1_, f2_, f3_ = st.columns(3)
    f1_.metric(
        "Correct catches", dfx["flagged_but_extraction_was_wrong"],
        help="No injected defect, but the extraction really was wrong.",
    )
    f2_.metric(
        "Perfect extraction, flagged anyway", dfx["flagged_with_perfect_extraction"],
    )
    f3_.metric(
        "Wasted review rate", f"{dfx['wasted_review_rate']:.1%}",
        delta=f"vs {dfx['naive_false_alarm_rate']:.1%} naive",
        delta_color="inverse",
        help="Only perfect-extraction flags cost reviewer time for nothing.",
    )
    if dfx.get("warranted_flag_ids"):
        st.info(
            f"**{len(dfx['warranted_flag_ids'])} correct catches.** All nine share one "
            "root cause, and it is OCR rather than the model: tesseract read the digit `0` "
            "in an IFSC code as the letter `O`, and the model copied that text faithfully. "
            "The IFSC validator caught all nine because a valid IFSC has the digit zero in "
            "the fifth position. The model reported confidence 1.0 on every one, so its own "
            "confidence gave no warning.",
            icon=":material/search:",
        )

    if errs:
        st.markdown("**What the confidence score missed**")
        st.caption(
            f"{errs['auto_approved']} documents with a wrong field passed every rule that "
            f"applied, scored {m['threshold_sweep']['lowest_non_forced_confidence']:.3f} or "
            f"higher ({errs['auto_approved_confidence_min']:.4f} to "
            f"{errs['auto_approved_confidence_max']:.4f}), and the score did not flag them."
        )

with tabs[2]:
    st.subheader("Confidence calibration")
    st.caption(
        "Does the confidence score mean what it says? A well-calibrated score has "
        "accuracy tracking confidence. This is the measurement that decides whether the "
        "model's self-report deserves the weight the blend gives it."
    )
    for key, title in (
        ("calibration_blended", "Blended confidence (what routing uses)"),
        ("calibration_llm", "Model self-reported confidence alone"),
    ):
        cal = m[key]
        st.markdown(f"**{title}** — ECE `{cal['expected_calibration_error']:.3f}` over "
                    f"{cal['graded_fields']} graded fields")
        rows = [
            {"band": f"{b['lo']:.2f}-{b['hi']:.2f}", "fields": b["n"],
             "accuracy %": round(b["accuracy"] * 100, 1),
             "mean confidence": round(b["mean_confidence"], 3)}
            for b in cal["buckets"] if b["n"]
        ]
        if key == "calibration_blended":
            blank = ex["false_negative"]
            st.caption(
                f"{cal['graded_fields'] - blank} fields where the model gave a value, plus "
                f"{blank} it wrongly left blank, which is graded as wrong.")
        if rows:
            df = pd.DataFrame(rows).set_index("band")
            st.dataframe(df, use_container_width=True)
            st.bar_chart(df[["accuracy %"]])

with tabs[3]:
    rag = m.get("rag")
    if not rag:
        st.info("Compliance Q&A was not evaluated in this run.")
    else:
        st.subheader("Compliance Q&A")
        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Citation precision", f"{rag['citation_precision']:.1%}")
        q2.metric("Retrieval recall", f"{rag['retrieval_recall']:.1%}")
        q3.metric("Correct refusals", f"{rag['refusal_accuracy']:.1%}")
        q4.metric("Fabricated citations", f"{rag['unresolvable_citation_rate']:.1%}")
        st.caption(
            f"{rag['questions']} labelled questions, {rag['answerable']} answerable and "
            f"{rag['unanswerable']} deliberately unanswerable. False refusal rate "
            f"{rag['false_refusal_rate']:.1%}. Keyword recall is a transparent proxy for "
            "correctness, not a measure of it: any one listed keyword counts as a hit, "
            "including common words, so its "
            f"{rag['keyword_recall_proxy']:.1%} is not a minimum for correctness."
        )
        if rag.get("per_question"):
            with st.expander("Per-question detail"):
                st.dataframe(
                    pd.DataFrame(rag["per_question"]),
                    use_container_width=True, hide_index=True,
                )

with tabs[4]:
    perf = m["performance"]
    cost = m["cost"]
    st.subheader("Latency and throughput")
    p1, p2, p3, p4 = st.columns(4)
    lat = perf["model_latency_s"]
    p1.metric("Mean model latency", f"{lat['mean']:.1f}s" if lat["mean"] else "n/a")
    p2.metric("p95", f"{lat['p95']:.1f}s" if lat["p95"] else "n/a")
    p3.metric("Tokens/s", perf["generation_tokens_per_s"] or "n/a")
    p4.metric("Mean tokens out", perf["tokens"]["mean_out"])
    st.caption(
        "Model latency is preserved through the response cache, so these describe real "
        "inference even on a cached re-run."
    )
    st.subheader("Cost")
    h = cost["derived_hosted_equivalent"]
    st.metric("Actual API spend", f"${cost['api_spend_usd']:.2f}")
    st.caption(cost["api_spend_note"])
    st.markdown(
        f"For scale only: the same token volume on `{h['model']}` at published list "
        f"prices would be about **${h['total_usd']:.2f}** for this corpus, "
        f"**${h['per_1000_documents_usd']:.2f}** per thousand documents."
    )
    st.caption(h["basis"])

with tabs[5]:
    base = m["review_effort_estimate"]
    st.subheader("Review effort")
    st.error(
        "**This is an estimate, not a measurement.** No human was timed reviewing these "
        "documents. Only the share routed to review is measured; the minutes per document "
        "are assumptions.",
        icon=":material/warning:",
    )
    a = base["assumptions"]
    st.markdown(
        f"""
| Input | Value | Source |
|---|---|---|
| Manual review per document | {a['manual_minutes_per_doc']} min | **assumed** |
| Assisted review per routed document | {a['assisted_minutes_per_doc']} min | **assumed** |
| Documents | {base['documents']} | measured |
| Documents needing attention | {base['documents_needing_human_attention']} | measured |
| Fully manual total | {base['manual_review_minutes_total']:.0f} min | derived |
| With ClauseIQ | {base['clauseiq_review_minutes_total']:.0f} min | derived |
| Difference | {base['minutes_saved']:.0f} min ({base['reduction_pct']:.1%}) | derived |
"""
    )
    st.caption(f"Assumption source: {a['source']}")
    st.caption(base["caveat"])
    if errs:
        st.warning(
            f"The time saving ignores the cost of the {errs['auto_approved']} auto-approved "
            "documents that contain a wrong field. Nobody reviews them, so finding and "
            "fixing those errors later is not counted.",
            icon=":material/warning:",
        )
