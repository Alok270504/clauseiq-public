"""Public read-only demo mode.

A hosted instance cannot run the model: ``gemma3:4b`` needs roughly 3.6 GB resident and
the affordable tiers provide 512 MB. So rather than deploy a live pipeline that cannot
work, the demo **replays the recorded outputs of a real local run** from ``data/demo/``,
and says so on every page.

Three properties this mode is built to hold:

1. **Nothing is fabricated.** Every field, confidence, validator verdict and citation a
   visitor sees was produced by an actual model run, and each artifact carries the model,
   prompt version, OCR engine and commit that produced it.
2. **No model, and no heavy dependency, is needed at runtime.** Because the answers are
   recorded, the demo drops torch, sentence-transformers and ChromaDB, which is what takes
   the footprint from about 539 MB to about 152 MB and makes a 512 MB instance viable.
3. **A question outside the recorded set is told so explicitly**, not given an
   "insufficient evidence" refusal. Those two statements mean entirely different things:
   one is a real finding about the corpus, the other is a limitation of the demo, and
   presenting the second as the first would misrepresent the retrieval gate the project
   argues for.

Read-only closes the two holes a public URL would otherwise open. Uploads would let a
stranger send a real KYC document, containing real personal data, to a server the author
operates. Reviewer actions would let anyone write into an append-only audit log that by
design cannot be cleaned up afterwards.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from clauseiq.config import REPO_ROOT, load_config
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.demo")

NOT_IN_DEMO = "NOT_IN_DEMO"


class ReadOnlyError(RuntimeError):
    """Raised when a write is attempted against a read-only demo instance."""


def is_enabled() -> bool:
    return bool(load_config().get("demo.enabled", False))


def is_read_only() -> bool:
    return is_enabled() and bool(load_config().get("demo.read_only", True))


def refuse_uploads_if_read_only() -> None:
    """Raise on a read-only instance. Called before an upload is read, let alone stored."""
    if is_read_only():
        raise ReadOnlyError(
            "uploads are disabled on the public demo. Nobody should be able to send a "
            "real identity document to a server they do not control, and this instance "
            "has no model to process it with. Browse the recorded corpus instead, or run "
            "ClauseIQ locally to extract your own documents."
        )


def pack_dir() -> Path:
    return REPO_ROOT / str(load_config().get("demo.pack", "data/demo"))


@lru_cache(maxsize=1)
def manifest() -> dict[str, Any]:
    path = pack_dir() / "manifest.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


@lru_cache(maxsize=1)
def qa_pack() -> dict[str, Any]:
    path = pack_dir() / "qa_pack.json"
    if not path.exists():
        log.warning("no demo Q&A pack at %s; compliance questions will all decline", path)
        return {}
    return json.loads(path.read_text())


def normalise_question(text: str) -> str:
    """Match questions on a normalised form.

    Case, surrounding whitespace and a trailing question mark must not decide whether a
    visitor gets the recorded answer. Kept identical to the builder's version.
    """
    return " ".join((text or "").lower().replace("?", " ").split())


def lookup_answer(question: str) -> dict[str, Any] | None:
    return qa_pack().get(normalise_question(question))


def recorded_questions() -> list[str]:
    """The questions this demo can answer, for the console to offer as examples."""
    return sorted(
        payload.get("question", key)
        for key, payload in qa_pack().items()
    )


def not_in_demo_answer(question: str) -> dict[str, Any]:
    """The response for a question the recorded set does not cover.

    Deliberately distinct from an insufficient-evidence refusal. The retrieval gate is a
    real feature of this system and the demo must not borrow its language to describe a
    hosting limitation.
    """
    return {
        "question": question,
        "answer": (
            f"{NOT_IN_DEMO}\n"
            "This public demo replays recorded answers and cannot run retrieval live, "
            "because the hosted instance has no model and no embedding stack. Pick one of "
            "the listed questions to see a real cited answer, or run the project locally "
            "to ask anything. Note that this is NOT the system's insufficient-evidence "
            "refusal, which is a different and genuine behaviour: that one fires when the "
            "corpus does not support a question, and you can see it by asking one of the "
            "listed off-corpus questions."
        ),
        "insufficient": True,
        "not_in_demo": True,
        "citations": [],
        "resolved_citations": [],
        "unresolved_citations": [],
        "retrieved": [],
        "evidence": [],
        "top_score": 0.0,
        "model": "replay",
        "prompt_version": manifest().get("provenance", {}).get("prompt_version", "?"),
        "latency_s": 0.0,
        "gated_before_model": False,
        "error": None,
    }


def extractions_dir() -> Path:
    return pack_dir() / "extractions"


def list_extractions() -> list[str]:
    directory = extractions_dir()
    if not directory.exists():
        return []
    return sorted(p.stem for p in directory.glob("*.json"))


def load_extraction(doc_id: str) -> dict[str, Any] | None:
    path = extractions_dir() / f"{doc_id}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())


def page_image(doc_id: str, page: int) -> Path | None:
    candidate = pack_dir() / "pages" / doc_id / f"page_{int(page):03d}.jpg"
    return candidate if candidate.exists() else None


def seed_database(force: bool = False) -> int:
    """Populate the review queue and audit log from the recorded artifacts.

    Hosted filesystems are ephemeral, so the demo rebuilds its database on first use
    rather than shipping one. Seeding through the normal ``enqueue`` path rather than by
    inserting rows means the audit log and its hash chain are genuinely constructed, so
    the Audit Log page's verification is real and not a staged value.

    Returns the number of documents seeded.
    """
    from clauseiq.review import enqueue, stats
    from clauseiq.schemas import ExtractedDocument

    if not force:
        existing = stats().get("total", 0)
        if existing:
            log.debug("database already holds %d document(s); not seeding", existing)
            return 0

    doc_ids = list_extractions()
    if not doc_ids:
        log.warning("no demo artifacts to seed from at %s", extractions_dir())
        return 0

    seeded = 0
    for doc_id in doc_ids:
        payload = load_extraction(doc_id)
        if not payload:
            continue
        payload.pop("_label", None)
        try:
            doc = ExtractedDocument(**payload)
        except Exception as exc:
            log.warning("could not load artifact %s: %s", doc_id, exc)
            continue
        try:
            enqueue(doc, actor="demo:seed")
            seeded += 1
        except Exception as exc:
            log.warning("could not seed %s: %s", doc_id, exc)

    log.info("seeded %d document(s) into the demo database", seeded)
    return seeded


def banner() -> dict[str, Any]:
    """What the surfaces display to explain the mode. One definition, both surfaces."""
    info = manifest()
    provenance = info.get("provenance", {})
    return {
        "enabled": is_enabled(),
        "read_only": is_read_only(),
        "title": "Public demo: recorded outputs from a real local run",
        "body": (
            "This instance has no language model. ClauseIQ is designed to run entirely on "
            "your own machine, which is the point of it: no document content leaves the "
            "host. A 4B model needs about 3.6 GB of memory and a free host gives 512 MB, "
            "so rather than deploy a pipeline that cannot work, this demo replays the "
            "recorded results of an actual local run."
        ),
        "guarantees": [
            "Every field, confidence, validator verdict and citation shown here is real "
            "model output, not a fixture.",
            "Uploads are disabled: nobody should be able to send a real identity document "
            "to a public server.",
            "Reviewer actions are disabled: the audit log is append-only by design and "
            "could not be cleaned up afterwards.",
        ],
        "provenance": provenance,
        "artifacts": info.get("artifacts"),
        "questions": info.get("questions"),
        "built_at": info.get("built_at"),
    }
