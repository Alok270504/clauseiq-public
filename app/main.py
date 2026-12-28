"""ClauseIQ console: entry page.

Run with ``make run`` (``streamlit run app/main.py``).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st

st.set_page_config(
    page_title="ClauseIQ", page_icon=":material/description:", layout="wide",
)

from _shared import api_mode, cfg, demo_notice, get_api, page_header  # noqa: E402

page_header(
    "ClauseIQ",
    "Audit-ready document intelligence for Indian BFSI onboarding and claims.",
)

config = cfg()

demo_notice()

st.markdown(
    """
ClauseIQ reads KYC documents, loan agreements and insurance claim forms, extracts the
fields a bank actually needs, scores how much it trusts each one, and **routes what it is
not sure about to a human** instead of guessing.

All inference runs locally. No document content leaves this machine, which makes the
data-residency position architectural rather than contractual.
"""
)

col1, col2, col3, col4 = st.columns(4)
try:
    counts = get_api().queue_stats()
    col1.metric("Documents processed", counts.get("total", 0))
    col2.metric("Auto-approved", counts.get("auto_approved", 0))
    col3.metric("Awaiting review", counts.get("pending", 0))
    col4.metric("Escalated", counts.get("escalated", 0))
except Exception as exc:
    st.info(f"No processed documents yet ({type(exc).__name__}). Run `make extract` first.")

st.divider()

left, right = st.columns(2)
with left:
    st.subheader("Pages")
    st.markdown(
        """
- **Upload & Extract** - run a document through the pipeline and see every field with its
  evidence.
- **Review Queue** - documents that need a human, usually because a check failed, with
  the page image beside the extracted fields.
- **Compliance Q&A** - ask a regulatory question and get an answer with citations, or an
  explicit "insufficient evidence".
- **Audit Log** - the append-only record, with hash-chain verification.
- **Metrics** - what the last evaluation run measured.
"""
    )

with right:
    st.subheader("Active configuration")
    st.markdown(
        f"""
| Setting | Value |
|---|---|
| Backend | `{config.get('llm.backend')}` |
| Model | `{config.get('llm.model')}` |
| Temperature | `{config.get('llm.temperature')}` (reproducible) |
| Review threshold | `{config.get('scoring.review_threshold')}` |
| Evidence threshold | `{config.get('rag.min_evidence_score')}` |
| Embeddings | `{config.get('rag.embed_model')}` |
| Pipeline | `{api_mode()}` |
"""
    )
    st.caption(
        "Every tunable lives in `config.yaml`. The evidence threshold comes from 16 "
        "easy questions; harder off-corpus ones can pass it and are left to the model to "
        "refuse. The review threshold "
        "turned out to be **inert** on this corpus: the deterministic validators do all "
        "the routing work, and it is kept as a fallback. EVAL_RESULTS.md section 9 "
        "has the sweep."
    )

st.divider()
st.caption(
    "Synthetic data only. Every name, identifier and amount in this corpus is fabricated. "
    "Aadhaar numbers are masked down to the last four digits in text, page images and saved PDFs."
)
