"""Shared helpers for the Streamlit console.

Streamlit reruns a page top to bottom on every interaction, so anything expensive must be
cached. The model backend and the retrieval index are cached as resources (one per
process); query results are not cached, because a reviewer needs to see the current state
of the queue after they act on it.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

import streamlit as st  # noqa: E402

from clauseiq.config import load_config, load_dotenv_if_present  # noqa: E402

load_dotenv_if_present()

# Confidence bands for the colour coding. The amber floor is the configured review
# threshold, so the colours a reviewer sees and the routing decision agree by
# construction rather than by coincidence.
GREEN = "#1a7f37"
AMBER = "#9a6700"
RED = "#b42318"
GREY = "#57606a"


def cfg():
    return load_config()


def confidence_colour(score: float, threshold: float | None = None) -> str:
    threshold = threshold if threshold is not None else float(cfg().get("scoring.review_threshold"))
    if score >= min(0.85, threshold + 0.15):
        return GREEN
    if score >= threshold:
        return AMBER
    return RED


def confidence_badge(score: float, threshold: float | None = None) -> str:
    colour = confidence_colour(score, threshold)
    return (
        f"<span style='background:{colour};color:#fff;padding:2px 8px;"
        f"border-radius:10px;font-size:0.78rem;font-weight:600'>{score:.2f}</span>"
    )


def status_pill(status: str) -> str:
    colours = {
        "pass": GREEN, "fail": RED, "not_applicable": GREY,
        "approved": GREEN, "auto_approved": GREEN,
        "pending": AMBER, "escalated": RED,
    }
    colour = colours.get(status, GREY)
    label = status.replace("_", " ")
    return (
        f"<span style='border:1px solid {colour};color:{colour};padding:1px 7px;"
        f"border-radius:10px;font-size:0.74rem'>{label}</span>"
    )


@st.cache_resource(show_spinner=False)
def get_api():
    """Return the object every page calls to do work.

    In ``local`` mode this is ``clauseiq.service``, imported and run in-process. In
    ``remote`` mode it is an ``ApiClient`` pointed at the FastAPI backend. The two expose
    the same method names and return the same plain dicts, so no page needs to know which
    one it has.

    Remote mode falls back to local with a visible warning rather than failing, because a
    console that refuses to start because a second service is down is worse than one that
    keeps working and says so.
    """
    mode = str(cfg().get("api.mode", "local")).lower()
    if mode != "remote":
        from clauseiq import service

        return service

    from clauseiq.client import ApiClient

    client = ApiClient(
        base_url=str(cfg().get("api.base_url")),
        timeout=float(cfg().get("api.timeout_s", 900)),
    )
    if client.reachable():
        return client

    from clauseiq import service

    st.session_state["api_fallback"] = str(cfg().get("api.base_url"))
    return service


def api_mode() -> str:
    """The mode actually in effect, which may differ from the configured one."""
    configured = str(cfg().get("api.mode", "local")).lower()
    if configured == "remote" and st.session_state.get("api_fallback"):
        return "local (remote unreachable)"
    return configured


@st.cache_resource(show_spinner=False)
def get_llm_backend():
    """One backend per process. Loading a local model is expensive."""
    from clauseiq.extract.backends import get_backend

    return get_backend()


@st.cache_resource(show_spinner="Loading the retrieval index...")
def get_index():
    from clauseiq.rag.index import load_index

    return load_index()


def backend_banner() -> None:
    """State plainly which backend is active, and where the work is happening.

    The heuristic backend produces real extractions but no reasoning, so a viewer must
    never be left guessing whether they are looking at model output.
    """
    mode = api_mode()
    if mode.startswith("local (remote"):
        st.sidebar.error(
            f"Configured for the API at `{st.session_state.get('api_fallback')}` but it "
            "is unreachable, so the pipeline is running in-process instead. Start the "
            "backend with `make api`.",
            icon=":material/link_off:",
        )
    elif mode == "remote":
        st.sidebar.info(
            f"Calling the API at `{cfg().get('api.base_url')}`", icon=":material/api:"
        )
    else:
        st.sidebar.caption("Pipeline running in-process (`api.mode: local`).")

    from clauseiq import demo

    if demo.is_enabled():
        st.sidebar.warning(
            "Public demo: replaying recorded results. No model is running here.",
            icon=":material/play_circle:",
        )
        st.sidebar.caption(
            "ClauseIQ is designed to run on your own machine. Clone the repository and "
            "run `make run` for the live pipeline."
        )
        return

    backend = str(cfg().get("llm.backend"))
    model = str(cfg().get("llm.model"))
    if backend == "ollama":
        st.sidebar.success(f"Local inference: `{model}`", icon=":material/memory:")
        st.sidebar.caption("No document content leaves this machine.")
    elif backend in ("heuristic", "mock"):
        st.sidebar.warning("Heuristic backend: no model is running.", icon=":material/rule:")
        st.sidebar.caption(
            "Extraction uses deterministic label matching. Compliance Q&A is unavailable. "
            "Set `llm.backend: ollama` in config.yaml for model-based extraction."
        )
    else:
        st.sidebar.info(f"Backend: `{backend}` / `{model}`")


def is_demo() -> bool:
    from clauseiq import demo

    return demo.is_enabled()


def is_read_only() -> bool:
    from clauseiq import demo

    return demo.is_read_only()


@st.cache_resource(show_spinner="Preparing the demo...")
def seed_demo_once() -> int:
    """Rebuild the demo's database on first use.

    Hosted filesystems are ephemeral, so the demo seeds from the recorded artifacts
    rather than shipping a database. Seeding through the normal enqueue path means the
    audit log and its hash chain are genuinely built, so the verification button on the
    Audit Log page is checking real work rather than a staged value.
    """
    from clauseiq import demo

    if not demo.is_enabled():
        return 0
    try:
        return demo.seed_database()
    except Exception as exc:
        st.warning(f"Could not prepare the demo database: {exc}")
        return 0


def demo_notice(compact: bool = False) -> None:
    """Explain the demo mode wherever a visitor might otherwise be misled."""
    from clauseiq import demo

    if not demo.is_enabled():
        return
    info = demo.banner()
    if compact:
        st.caption(
            ":material/play_circle: Replaying recorded results from a real local run. "
            "Uploads and reviewer actions are disabled."
        )
        return

    with st.container(border=True):
        st.markdown(f"### :material/play_circle: {info['title']}")
        st.markdown(info["body"])
        for item in info["guarantees"]:
            st.markdown(f"- {item}")
        provenance = info.get("provenance") or {}
        if provenance:
            st.caption(
                "Recorded from model `{model}`, prompt `{prompt_version}`, commit "
                "`{git_sha}`, corpus as of {corpus_as_of}.".format(
                    model=provenance.get("model", "?"),
                    prompt_version=provenance.get("prompt_version", "?"),
                    git_sha=provenance.get("git_sha", "?"),
                    corpus_as_of=provenance.get("corpus_as_of", "?"),
                )
                + f" {info.get('artifacts', '?')} documents and "
                f"{info.get('questions', '?')} questions available."
            )


def page_header(title: str, subtitle: str = "") -> None:
    seed_demo_once()
    st.title(title)
    if subtitle:
        st.caption(subtitle)
    backend_banner()


def rule_note(field: dict) -> str | None:
    """Say what the model answered, on a field that a rule has since changed."""
    from clauseiq.extract.corrections import RULES

    rule = field.get("changed_by_rule")
    if not rule:
        return None
    return (f"Changed by the rule `{rule}`: {RULES.get(rule, 'no description')}. "
            f"The model answered: “{field.get('model_value')}”")


def page_image_note(artifact: dict, page_number: int) -> str | None:
    """Explain the grey patches, so that nobody takes them for a fault in the scan."""
    status = next((p.get("image_status") for p in artifact.get("pages", [])
                   if int(p.get("page_number", 0)) == page_number), None)
    if status == "masked":
        return ("Aadhaar digits, QR codes and anything that could not be read are covered on "
                "this image.")
    return None


def page_image_path(artifact: dict, page_number: int) -> Path | None:
    """Resolve a locally stored page image from the artifact's recorded path."""
    for page in artifact.get("pages", []):
        if int(page.get("page_number", 0)) == page_number and page.get("image_path"):
            candidate = REPO_ROOT / str(page["image_path"])
            if candidate.exists():
                return candidate
    return None


def resolve_page_image(api, artifact: dict, page_number: int) -> Path | None:
    """Get a page image in whichever mode the console is running in.

    Local mode reads the path the artifact recorded. Remote mode asks the API for the
    bytes and caches them to a temporary file, because the console renders images from a
    filesystem path and making every page handle two kinds of image source would spread
    the local/remote distinction across the UI instead of containing it here.
    """
    local = page_image_path(artifact, page_number)
    if local is not None:
        return local

    doc_id = artifact.get("doc_id")
    if not doc_id or not hasattr(api, "page_image"):
        return None
    try:
        return api.page_image(doc_id, page_number)
    except Exception:
        return None
