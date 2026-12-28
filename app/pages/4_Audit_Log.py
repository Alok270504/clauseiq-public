"""The append-only audit log, with hash-chain verification."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import streamlit as st

from _shared import demo_notice, get_api, page_header

st.set_page_config(page_title="Audit Log", page_icon=":material/receipt_long:",
                   layout="wide")
page_header(
    "Audit Log",
    "Append-only and hash-chained. Every extraction, override, approval and escalation "
    "is recorded here.",
)

api = get_api()

demo_notice(compact=True)

st.markdown(
    """
This log is protected two ways. SQLite triggers reject `UPDATE` and `DELETE`, so no code
path can rewrite history. Each row also stores the hash of the row before it and a hash
over its own contents, so an edit made by going *around* the triggers still breaks
verification from that point on.
"""
)

col1, col2 = st.columns([1, 3])
if col1.button("Verify hash chain", type="primary"):
    result = api.verify_audit_chain()
    if result["verified"]:
        col2.success(result["message"], icon=":material/verified:")
    else:
        col2.error(
            f"Chain verification FAILED: {result['message']}", icon=":material/warning:"
        )

entries = api.audit_entries(limit=1000)
if not entries:
    st.info("The log is empty. Run `make extract` to process the corpus.")
    st.stop()

doc_ids = sorted({e["doc_id"] for e in entries if e["doc_id"]})
actions = sorted({e["action"] for e in entries})
f1, f2 = st.columns(2)
action_filter = f1.multiselect("Action", actions, default=actions)
doc_filter = f2.selectbox("Document", ["(all)"] + doc_ids)

rows = []
for e in entries:
    if e["action"] not in action_filter:
        continue
    if doc_filter != "(all)" and e["doc_id"] != doc_filter:
        continue
    rows.append({
        "id": e["id"],
        "timestamp": e["ts"],
        "actor": e["actor"],
        "action": e["action"],
        "document": e["doc_id"] or "",
        "field": e["field_name"] or "",
        "old value": e["old_value"] or "",
        "new value": e["new_value"] or "",
        "reason": e["reason"] or "",
        "row hash": e["row_hash"][:12] + "...",
        "prev hash": e["prev_hash"][:12] + "...",
    })

st.caption(f"{len(rows)} of {len(entries)} entries shown, newest first.")
st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True, height=440)

overrides = [e for e in entries if e["action"] == "override"]
st.subheader(f"Reviewer corrections ({len(overrides)})")
st.caption(
    "Each correction captures what the model produced, what a human decided instead, and "
    "why. That satisfies the audit requirement and is simultaneously the training signal "
    "the self-improving-extraction roadmap item needs."
)
if not overrides:
    st.info("No corrections recorded yet.")
else:
    for e in overrides[:40]:
        with st.expander(
            f"{e['doc_id']} · {e['field_name']} · {e['actor']} · {e['ts']}"
        ):
            a, b = st.columns(2)
            a.markdown(f"**Model read**\n\n`{e['old_value']}`")
            b.markdown(f"**Corrected to**\n\n`{e['new_value']}`")
            st.markdown(f"**Reason:** {e['reason']}")
            if e.get("payload"):
                st.caption(" · ".join(
                    f"{k}: {v}" for k, v in e["payload"].items() if v is not None
                ))
