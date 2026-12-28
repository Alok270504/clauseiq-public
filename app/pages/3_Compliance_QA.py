"""Compliance question answering with citations."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from _shared import demo_notice, get_api, is_demo, page_header

st.set_page_config(page_title="Compliance Q&A", page_icon=":material/gavel:", layout="wide")
page_header(
    "Compliance Q&A",
    "Answers are drawn only from the reference corpus, with citations. When the corpus "
    "does not cover a question, the system says so instead of guessing.",
)

from clauseiq.config import load_config  # noqa: E402

INSUFFICIENT = "INSUFFICIENT_EVIDENCE"

api = get_api()
config = load_config()

st.info(
    "The reference corpus holds **paraphrased summaries** of RBI, IRDAI and DPDP Act "
    "material written for this project. They are not authoritative and not legal advice. "
    "Where a question turns on exact wording or an exact threshold, read the source "
    "instrument.",
    icon=":material/info:",
)

demo_notice(compact=True)

DEMO = is_demo()
if DEMO:
    # The recorded set is the only thing this instance can answer, so the examples must
    # come from it. The console's own hand-written examples were worded differently from
    # the labelled questions, and offering those here would have had a visitor's very
    # first click return "not in this demo".
    from clauseiq import demo as _demo

    examples = _demo.recorded_questions()
    st.caption(
        f"This demo replays {len(examples)} recorded answers. Anything else returns an "
        "explicit not-in-demo response, which is **not** the same as the system's "
        "insufficient-evidence refusal: to see that genuine behaviour, ask one of the "
        "off-corpus questions in the list, such as the one about the capital of France."
    )
else:
    examples = [
        "How often must a bank refresh KYC records for a high risk customer?",
        "How recent must an electricity bill be to serve as proof of address?",
        "What ownership percentage makes someone a beneficial owner of a company?",
        "Within what period must an insurer settle a claim after receiving the last document?",
        "May loan disbursement pass through an account controlled by a lending service provider?",
        "What is the capital of France?",
    ]
picked = st.selectbox("Example questions", ["(type my own)"] + examples)
default = "" if picked.startswith("(") else picked

with st.form("ask"):
    question = st.text_area("Question", value=default, height=80)
    c1, c2, c3 = st.columns([1, 1, 2])
    role = c1.selectbox("Asking as", ["analyst", "branch officer", "compliance", "auditor"])
    channel = c2.selectbox("Channel", ["console", "voice", "api"])
    submitted = c3.form_submit_button("Ask", type="primary")

if submitted and question.strip():
    try:
        with st.spinner("Retrieving and answering..."):
            st.session_state["last_answer"] = api.ask(
                question.strip(), role=role, channel=channel
            )
    except Exception as exc:
        st.error(f"{type(exc).__name__}: {exc}")

answer = st.session_state.get("last_answer")
if answer is None:
    st.stop()

st.divider()
threshold = float(config.get("rag.min_evidence_score"))

evidence = answer.get("evidence", [])

if answer.get("not_in_demo"):
    st.info("**Not in this demo**", icon=":material/play_disabled:")
    st.markdown(answer["answer"].replace("NOT_IN_DEMO", "").strip())
elif answer["insufficient"]:
    st.warning("**Insufficient evidence**", icon=":material/report:")
    body = answer["answer"].replace(INSUFFICIENT, "").strip()
    st.markdown(body or "The corpus does not cover this question.")
    if answer.get("gated_before_model"):
        st.caption(
            f"Refused before the model ran: best evidence score "
            f"{answer['top_score']:.2f} is below the threshold {threshold:.2f}. "
            "This decision is deterministic and does not depend on the model."
        )
else:
    st.success("Answer", icon=":material/check_circle:")
    st.markdown(answer["answer"])

m1, m2, m3, m4 = st.columns(4)
m1.metric(
    "Evidence score", f"{answer['top_score']:.2f}", help=f"Threshold {threshold:.2f}"
)
m2.metric("Chunks retrieved", len(evidence))
m3.metric("Citations", len(answer.get("citations", [])))
m4.metric("Latency", f"{answer['latency_s']:.1f}s")

if answer.get("error"):
    st.error(answer["error"])

if answer.get("unresolved_citations"):
    st.error(
        "**Unverifiable citations.** The answer cited "
        + ", ".join(f"`{c}`" for c in answer["unresolved_citations"])
        + ", which were not among the retrieved excerpts. Treat those claims as "
          "unsupported: a citation nobody can resolve is not evidence."
    )

st.subheader("Evidence")
st.caption(
    "Every excerpt the model was given, in the order it saw them. Citations the answer "
    "actually used are marked."
)
for e in evidence:
    used = bool(e.get("cited"))
    label = (
        f"{'✓ cited  ' if used else '          '}"
        f"{e['citation']} — {e['title']}"
    )
    with st.expander(label, expanded=used):
        if e.get("heading"):
            st.markdown(f"**{e['heading']}**")
        st.markdown(e["text"])
        bits = [f"similarity {e['similarity']:.3f}"]
        if e.get("vector_rank"):
            bits.append(f"vector rank {e['vector_rank']}")
        if e.get("bm25_rank"):
            bits.append(f"BM25 rank {e['bm25_rank']}")
        if e.get("rerank_score") is not None:
            bits.append(f"rerank {e['rerank_score']:.3f}")
        if e.get("effective_date"):
            bits.append(f"effective {e['effective_date']} (v{e['version']})")
        if e.get("regulator"):
            bits.append(e["regulator"])
        st.caption(" · ".join(bits))
