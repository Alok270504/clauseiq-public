"""Upload a document and run it through the pipeline."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from _shared import (
    confidence_badge, demo_notice, get_api, is_read_only, page_header, page_image_note,
    resolve_page_image, rule_note, status_pill,
)

st.set_page_config(page_title="Upload & Extract", page_icon=":material/upload_file:",
                   layout="wide")
page_header("Upload & Extract", "Run one document through ingest, classify, extract, "
                                "validate and score.")

from clauseiq.config import load_config  # noqa: E402

api = get_api()
config = load_config()

demo_notice(compact=True)

READ_ONLY = is_read_only()
if READ_ONLY:
    st.info(
        "**Uploads are disabled on this public demo.** Nobody should be able to send a "
        "real identity document to a server they do not control, and this instance has "
        "no model to process one with. Browse the recorded corpus below: every field, "
        "confidence and validator verdict shown is real output from an actual run.",
        icon=":material/lock:",
    )
    source = "Pick from the synthetic corpus"
else:
    source = st.radio(
        "Document source", ["Pick from the synthetic corpus", "Upload a PDF"],
        horizontal=True,
    )

uploaded = None
corpus_doc_id: str | None = None
if source == "Pick from the synthetic corpus":
    corpus = api.corpus_documents()
    if not corpus:
        st.warning("No corpus found. Generate it with `make data`.")
    else:
        labels = {
            d["doc_id"]: f"{d['doc_id']}  ·  {d.get('doc_type', '?')}"
                         f"{'  ·  scanned' if d.get('is_scanned') else ''}"
            for d in corpus
        }
        corpus_doc_id = st.selectbox(
            "Document", list(labels), format_func=lambda k: labels[k]
        )
else:
    uploaded = st.file_uploader("PDF", type=["pdf"])
    st.caption(
        "The original file is not kept. ClauseIQ saves a copy with any Aadhaar number it "
        "finds masked, and records the original's SHA-256 so the file can be recognised later."
    )

col_a, col_b = st.columns([1, 3])
force_type = col_a.selectbox(
    "Force document type",
    ["(classify automatically)"] + [t["key"] for t in api.document_types()],
)
button_label = "Show recorded result" if READ_ONLY else "Extract"
run = col_b.button(
    button_label, type="primary",
    disabled=uploaded is None and corpus_doc_id is None,
)

if run:
    model = config.get("llm.model")
    spinner = (
        "Loading the recorded result..." if READ_ONLY
        else f"Running the pipeline with `{model}`. Local inference takes 40 to 180s."
    )
    try:
        with st.spinner(spinner):
            if corpus_doc_id and force_type.startswith("("):
                # The bundled corpus has a labelled reference name for the
                # reference-name check, and its responses are usually cached.
                st.session_state["last_doc"] = api.extract_corpus_document(
                    corpus_doc_id, actor="console:upload"
                )
            elif corpus_doc_id:
                st.session_state["last_doc"] = api.extract(
                    config.path_for("raw") / f"{corpus_doc_id}.pdf",
                    doc_type=force_type, actor="console:upload",
                )
            else:
                # Sent as bytes, so the original is never written to a temporary file.
                st.session_state["last_doc"] = api.extract_upload(
                    uploaded.name, uploaded.getvalue(),
                    doc_type=None if force_type.startswith("(") else force_type,
                    actor="console:upload",
                )
    except Exception as exc:
        st.error(f"Extraction failed: {type(exc).__name__}: {exc}")

artifact = st.session_state.get("last_doc")
if not artifact:
    st.info("Pick or upload a document, then press Extract.")
    st.stop()

st.divider()

threshold = float(config.get("scoring.review_threshold"))
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Document type", artifact["doc_type_label"] or artifact["doc_type"])
m2.metric("Confidence", f"{artifact['document_confidence']:.2f}")
m3.metric("Routed to", "Human review" if artifact["requires_review"] else "Auto-approved")
m4.metric("Latency", f"{artifact['latency_s']:.1f}s")
m5.metric("OCR used", "yes" if any(p["used_ocr"] for p in artifact["pages"]) else "no")

st.caption(
    f"Classified by **{artifact['classified_by']}** "
    f"(confidence {artifact['classifier_confidence']:.2f}) · "
    f"model `{artifact['model']}` · prompt `{artifact['prompt_version']}` · "
    f"commit `{artifact['git_sha']}` · "
    f"{artifact['prompt_tokens']} in / {artifact['completion_tokens']} out tokens"
    + (" · served from cache" if artifact.get("cache_hit") else "")
    + (f" · original file SHA-256 `{artifact['source_sha256']}`"
       if artifact.get("source_sha256") else "")
)

if artifact["requires_review"]:
    st.warning("**Routed to human review**\n\n" + "\n".join(
        f"- {r}" for r in artifact["review_reasons"]))
else:
    st.success("Auto-approved: every field passed its checks and scored above the threshold.")

if artifact.get("errors"):
    st.error("Ingestion or extraction reported:\n\n" + "\n".join(
        f"- {e}" for e in artifact["errors"]))

st.subheader("Extracted fields")
left, right = st.columns([3, 2])

with left:
    for field in artifact["fields"]:
        badge = confidence_badge(field["confidence"], threshold)
        pill = status_pill(field["validation_status"])
        required = " *" if field["required"] else ""
        value = field["value"] if field["value"] is not None else "_(not present)_"
        st.markdown(
            f"**{field['name']}**{required} &nbsp; {badge} &nbsp; {pill}<br/>"
            f"<span style='font-size:1.02rem'>{value}</span>",
            unsafe_allow_html=True,
        )
        details = []
        if field.get("source_page"):
            details.append(f"page {field['source_page']}")
        if field.get("source_span"):
            details.append(f"evidence: “{field['source_span']}”")
        if field.get("validation_message"):
            details.append(field["validation_message"])
        details.append(
            f"model {field['llm_confidence']:.2f} · OCR {field['ocr_quality']:.2f}"
        )
        st.caption(" · ".join(details))
        if note := rule_note(field):
            st.caption(f":material/rule: {note}")
        st.divider()
    st.caption("`*` marks a field required for the document to be complete.")

with right:
    st.markdown("**Source page**")
    pages = [p["page_number"] for p in artifact["pages"]] or [1]
    chosen_page = st.selectbox("Page", pages, key="upload_page")
    image = resolve_page_image(api, artifact, int(chosen_page))
    if image:
        st.image(str(image), use_container_width=True)
        if note := page_image_note(artifact, int(chosen_page)):
            st.caption(note)
    else:
        st.info("No page image was stored for this document.")
    signals = next(
        (p for p in artifact["pages"] if p["page_number"] == int(chosen_page)), None
    )
    if signals:
        st.caption(
            f"{signals['char_count']} characters · "
            f"{'OCR' if signals['used_ocr'] else 'native text layer'}"
            + (f" · OCR confidence {signals['ocr_confidence']:.2f}"
               if signals.get("ocr_confidence") is not None else "")
            + (f" · script {signals['script']}" if signals.get("script") else "")
        )
