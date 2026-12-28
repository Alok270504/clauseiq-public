"""The human review queue: page image beside extracted fields, with overrides."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from _shared import (
    confidence_badge, demo_notice, get_api, is_read_only, page_header, page_image_note,
    resolve_page_image, rule_note, status_pill,
)

st.set_page_config(page_title="Review Queue", page_icon=":material/fact_check:",
                   layout="wide")
page_header(
    "Review Queue",
    "Documents that need a human, usually because a check failed. Every action is recorded in the "
    "append-only audit log.",
)

from clauseiq.config import load_config  # noqa: E402
from clauseiq.review import (  # noqa: E402
    STATUS_APPROVED, STATUS_ESCALATED, STATUS_PENDING,
)

api = get_api()
config = load_config()
threshold = float(config.get("scoring.review_threshold"))

demo_notice(compact=True)
READ_ONLY = is_read_only()
if READ_ONLY:
    st.info(
        "**Reviewer actions are disabled on this public demo.** The audit log is "
        "append-only by design, so anything a visitor wrote could not be cleaned up "
        "afterwards. The forms below still render so the workflow is visible, and the "
        "Audit Log page shows how each document was extracted and routed. No human "
        "review is recorded in it.",
        icon=":material/lock:",
    )

reviewer = st.sidebar.text_input("Reviewer", value="asha.menon", disabled=READ_ONLY)
if not reviewer.strip():
    st.sidebar.error("A reviewer name is required: every action is attributed.")
    st.stop()
actor = f"reviewer:{reviewer.strip()}"

counts = api.queue_stats()
c1, c2, c3, c4 = st.columns(4)
c1.metric("Pending", counts.get(STATUS_PENDING, 0))
c2.metric("Approved", counts.get(STATUS_APPROVED, 0))
c3.metric("Auto-approved", counts.get("auto_approved", 0))
c4.metric("Escalated", counts.get(STATUS_ESCALATED, 0))

status_filter = st.selectbox(
    "Show", [STATUS_PENDING, STATUS_ESCALATED, STATUS_APPROVED, "auto_approved", "all"],
)
items = api.list_documents(status=None if status_filter == "all" else status_filter)

if not items:
    st.success(f"Nothing with status `{status_filter}`.")
    st.stop()

st.caption(f"{len(items)} document(s), lowest confidence first.")
labels = [
    f"{i['doc_id']}  ·  {i['document_confidence']:.2f}  ·  {i['doc_type']}"
    for i in items
]
selected = st.selectbox("Document", range(len(items)), format_func=lambda i: labels[i])
item = items[selected]
artifact = item["artifact"]
doc_id = item["doc_id"]

st.divider()
head1, head2, head3 = st.columns([2, 1, 1])
head1.markdown(f"### {doc_id}")
head1.caption(
    f"{artifact.get('doc_type_label', item['doc_type']) } · model "
    f"`{artifact.get('model', '?')}` · prompt `{artifact.get('prompt_version', '?')}`"
)
head2.metric("Document confidence", f"{item['document_confidence']:.2f}")
head3.markdown("**Status**<br/>" + status_pill(item["status"]), unsafe_allow_html=True)

if item["review_reasons"]:
    st.warning("**Why this needs a human**\n\n" + "\n".join(
        f"- {r}" for r in item["review_reasons"]))

fields_col, page_col = st.columns([3, 2])

with page_col:
    st.markdown("**Source document**")
    pages = [p["page_number"] for p in artifact.get("pages", [])] or [1]
    page_no = st.selectbox("Page", pages, key=f"page_{doc_id}")
    image = resolve_page_image(api, artifact, int(page_no))
    if image:
        st.image(str(image), use_container_width=True)
        if note := page_image_note(artifact, int(page_no)):
            st.caption(note)
    else:
        st.info("No page image stored. Re-run extraction with image saving enabled.")

with fields_col:
    st.markdown("**Extracted fields**")
    st.caption(
        "Correct a value and give a reason. The original model output, your correction "
        "and the reason are all written to the audit log."
    )
    for field in artifact.get("fields", []):
        name = field["name"]
        badge = confidence_badge(field["confidence"], threshold)
        pill = status_pill(field["validation_status"])
        flagged = (
            field["validation_status"] == "fail"
            or field["confidence"] < threshold
        )
        marker = " :material/priority_high:" if flagged else ""
        rule = "  ·  :material/rule: changed by a rule" if field.get("changed_by_rule") else ""
        with st.expander(
            f"{name}{marker}  —  "
            f"{field['value'] if field['value'] is not None else '(empty)'}{rule}",
            expanded=flagged,
        ):
            st.markdown(f"{badge} &nbsp; {pill}", unsafe_allow_html=True)
            if field.get("source_span"):
                st.caption(f"Evidence, page {field.get('source_page')}: “{field['source_span']}”")
            if note := rule_note(field):
                st.caption(f":material/rule: {note}")
            if field.get("validation_message"):
                st.caption(f"Validator: {field['validation_message']}")
            st.caption(
                f"Model confidence {field['llm_confidence']:.2f} · "
                f"OCR quality {field['ocr_quality']:.2f} · blended {field['confidence']:.2f}"
            )
            if field.get("overridden"):
                st.info(
                    f"Already corrected. The model originally read: "
                    f"`{field.get('original_value')}`"
                )

            with st.form(f"override_{doc_id}_{name}"):
                new_value = st.text_input(
                    "Corrected value", value=field["value"] or "",
                    key=f"v_{doc_id}_{name}", disabled=READ_ONLY,
                )
                reason = st.text_input(
                    "Reason for the correction", key=f"r_{doc_id}_{name}",
                    placeholder="e.g. OCR misread the final character",
                    disabled=READ_ONLY,
                )
                if st.form_submit_button("Save correction", disabled=READ_ONLY):
                    if not reason.strip():
                        st.error("A reason is required. An unexplained override cannot be audited.")
                    else:
                        try:
                            api.override(
                                doc_id, name, new_value.strip() or None,
                                actor=actor, reason=reason.strip(),
                            )
                            st.success("Correction recorded.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"{type(exc).__name__}: {exc}")

st.divider()
st.markdown("### Decision")
d1, d2 = st.columns(2)

with d1:
    with st.form(f"approve_{doc_id}"):
        st.markdown("**Approve**")
        note = st.text_input("Note (optional)", key=f"an_{doc_id}")
        if st.form_submit_button(
            "Approve document", type="primary", disabled=READ_ONLY
        ):
            api.approve(doc_id, actor=actor, reason=note.strip() or None)
            st.success(f"{doc_id} approved.")
            st.rerun()

with d2:
    with st.form(f"escalate_{doc_id}"):
        st.markdown("**Escalate**")
        reasons = list(config.get("review.escalation_reasons"))
        chosen = st.selectbox("Reason", reasons, key=f"er_{doc_id}")
        detail = st.text_input("Detail", key=f"ed_{doc_id}")
        if st.form_submit_button("Escalate document", disabled=READ_ONLY):
            full = chosen + (f" — {detail.strip()}" if detail.strip() else "")
            try:
                api.escalate(doc_id, actor=actor, reason=full)
                st.success(f"{doc_id} escalated.")
                st.rerun()
            except Exception as exc:
                st.error(f"{type(exc).__name__}: {exc}")
