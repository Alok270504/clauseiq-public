"""Service layer: the operations ClauseIQ offers, independent of how they are reached.

Both surfaces call this one module. The FastAPI app in ``clauseiq.api`` wraps these
functions as HTTP endpoints, and the Streamlit console calls them directly when it runs
in local mode.

**Everything here returns plain JSON-ready dicts, deliberately.** That is what makes the
console's local and remote modes interchangeable: ``clauseiq.client.ApiClient`` exposes
the same method names and returns the same shapes over HTTP, so the console swaps one for
the other with a single line and no change to any page. Had this layer returned the rich
in-process objects (``ExtractedDocument``, ``Answer``, ``Retrieved``), every page would
have needed a parallel rendering path for deserialised data, and the split would have
added a layer without adding a capability.

The functions are thin on purpose. Business logic stays in the modules that own it; this
is a boundary, not a place to put behaviour.
"""

from __future__ import annotations

import json
import secrets
import shutil
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.service")


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------

def health() -> dict[str, Any]:
    """Liveness plus the state of every dependency.

    Reports each dependency separately rather than a single boolean, because the useful
    question is never "is it up" but "which part is missing": the console can run with
    Ollama down (the corpus pages still work) and the Q&A page cannot.
    """
    cfg = load_config()
    checks: dict[str, Any] = {}

    try:
        import ollama

        models = ollama.Client(timeout=5).list().get("models", [])
        names = [m.get("model") or m.get("name") for m in models if m]
        wanted = str(cfg.get("llm.model"))
        checks["ollama"] = {
            "reachable": True,
            "models_installed": len(names),
            "configured_model": wanted,
            "configured_model_present": any(
                n == wanted or n.split(":")[0] == wanted.split(":")[0] for n in names
            ),
        }
    except Exception as exc:
        checks["ollama"] = {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}

    from clauseiq.ingest.ocr import select_engine

    checks["ocr"] = {"engine": select_engine()}

    db = cfg.path_for("db")
    checks["database"] = {"exists": db.exists(), "path": str(db)}

    chroma = cfg.path_for("chroma")
    checks["rag_index"] = {"built": (chroma / "chunks.json").exists()}

    raw = cfg.path_for("raw")
    checks["corpus"] = {
        "documents": len(list(raw.glob("*.pdf"))) if raw.exists() else 0
    }

    metrics = cfg.path_for("out") / "metrics.json"
    checks["evaluation"] = {"available": metrics.exists()}

    from clauseiq import demo

    if demo.is_enabled():
        info = demo.manifest()
        checks["demo"] = {
            "enabled": True,
            "read_only": demo.is_read_only(),
            "recorded_artifacts": info.get("artifacts"),
            "recorded_questions": info.get("questions"),
            "provenance": info.get("provenance", {}),
        }

    # "ok" means the service can answer requests, not that every feature is usable.
    return {"status": "ok", "checks": checks}


def configuration() -> dict[str, Any]:
    """The active configuration, as the console's status bar and the API both report it."""
    cfg = load_config()
    return {
        "backend": str(cfg.get("llm.backend")),
        "model": str(cfg.get("llm.model")),
        "temperature": float(cfg.get("llm.temperature")),
        "seed": int(cfg.get("llm.seed")),
        "review_threshold": float(cfg.get("scoring.review_threshold")),
        "min_evidence_score": float(cfg.get("rag.min_evidence_score")),
        "embed_model": str(cfg.get("rag.embed_model")),
        "rerank_enabled": bool(cfg.get("rag.rerank_enabled", True)),
        "corpus_as_of": str(cfg.get("corpus.as_of_date", "unpinned")),
        "scoring_weights": {k: float(v) for k, v in cfg.get("scoring.weights").items()},
        "escalation_reasons": list(cfg.get("review.escalation_reasons")),
        "demo": demo_banner(),
    }


def demo_banner() -> dict[str, Any]:
    """Demo-mode status, so both surfaces explain the mode identically."""
    from clauseiq import demo

    return demo.banner()


def document_types() -> list[dict[str, Any]]:
    from clauseiq.schemas import DOC_TYPES

    return [
        {
            "key": key,
            "label": s.label,
            "regulation": s.regulation,
            "fields": [
                {"name": f.name, "kind": f.kind, "required": f.required,
                 "description": f.description}
                for f in s.fields
            ],
        }
        for key, s in DOC_TYPES.items()
    ]


def corpus_documents() -> list[dict[str, Any]]:
    """The synthetic corpus available to extract, for the console's picker.

    A demo deployment ships the recorded artifacts but not the source PDFs, which are
    git-ignored and regenerable, so the list comes from the recorded set instead.
    """
    from clauseiq import demo

    cfg = load_config()
    raw = cfg.path_for("raw")
    labels = cfg.path_for("labels")

    have_pdfs = raw.exists() and any(raw.glob("*.pdf"))
    if demo.is_enabled() and not have_pdfs:
        out = []
        for doc_id in demo.list_extractions():
            artifact = demo.load_extraction(doc_id) or {}
            out.append({
                "doc_id": doc_id,
                "filename": f"{doc_id}.pdf",
                "doc_type": artifact.get("doc_type"),
                "is_scanned": any(
                    p.get("used_ocr") for p in artifact.get("pages", [])
                ),
                "n_pages": len(artifact.get("pages", [])) or None,
            })
        return out

    out = []
    for pdf in sorted(raw.glob("*.pdf")) if raw.exists() else []:
        entry: dict[str, Any] = {"doc_id": pdf.stem, "filename": pdf.name}
        label_path = labels / f"{pdf.stem}.json"
        if label_path.exists():
            label = json.loads(label_path.read_text())
            entry.update(
                doc_type=label.get("doc_type"),
                is_scanned=bool(label.get("is_scanned")),
                n_pages=label.get("n_pages"),
            )
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

def extract(
    pdf_path: str | Path,
    *,
    doc_id: str | None = None,
    doc_type: str | None = None,
    reference_name: str | None = None,
    enqueue_result: bool = True,
    actor: str = "api",
) -> dict[str, Any]:
    """Run the pipeline over a PDF that is already on this machine, and return the artifact."""
    from clauseiq import demo

    demo.refuse_uploads_if_read_only()
    return _extract(
        pdf_path, doc_id=doc_id, doc_type=doc_type, reference_name=reference_name,
        enqueue_result=enqueue_result, actor=actor,
    )


def _extract(pdf_path: str | Path, *, enqueue_result: bool, actor: str, **options: Any) -> dict[str, Any]:
    from clauseiq.extract import extract_document
    from clauseiq.extract.backends import get_backend
    from clauseiq.review import enqueue

    doc = extract_document(pdf_path, backend=get_backend(), **options)
    if enqueue_result:
        try:
            enqueue(doc, actor=actor)
        except Exception as exc:        # a queue failure must not lose the extraction
            log.warning("queueing %s failed: %s", doc.doc_id, exc)
    return doc.as_dict()


def extract_corpus_document(
    doc_id: str, *, actor: str = "api", enqueue_result: bool = True
) -> dict[str, Any]:
    """Extract a document from the bundled corpus by id, using its labelled reference name.

    In demo mode this returns the **recorded** artifact for that document rather than
    running the pipeline. The content is identical to what the live pipeline produced,
    because it is literally that output.
    """
    from clauseiq import demo

    if demo.is_enabled():
        artifact = demo.load_extraction(doc_id)
        if artifact is None:
            raise FileNotFoundError(f"no recorded result for {doc_id!r}")
        artifact.pop("_label", None)
        artifact["replayed"] = True
        return artifact

    cfg = load_config()
    pdf = cfg.path_for("raw") / f"{doc_id}.pdf"
    if not pdf.exists():
        raise FileNotFoundError(f"no corpus document {doc_id!r}")

    reference_name = None
    label_path = cfg.path_for("labels") / f"{doc_id}.json"
    if label_path.exists():
        reference_name = json.loads(label_path.read_text()).get("reference_name")

    return extract(
        pdf, doc_id=doc_id, reference_name=reference_name,
        enqueue_result=enqueue_result, actor=actor,
    )


def _upload_id(name: str) -> str:
    """A document ID no other upload has, starting with the file's own name.

    An upload's page images, masked copy and queue entry are all stored under this ID. It used
    to be the file name alone, so a second ``scan.pdf`` replaced all three, and a reviewer who
    opened the first person's document was shown the second person's page.
    """
    from clauseiq.privacy import mask_in_name

    # Letters only: a digit could join up with a number in the file name. No l or o, which the
    # Aadhaar matcher reads as digits.
    tag = "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz") for _ in range(8))
    # Masked before it is cut, so that half a number is never left showing. File systems allow
    # a name 255 bytes, and the tag and the file ending need some of them.
    return f"{mask_in_name(name).encode()[:200].decode(errors='ignore')}_{tag}"


def extract_upload(
    filename: str,
    content: bytes,
    *,
    doc_type: str | None = None,
    reference_name: str | None = None,
    enqueue_result: bool = True,
    actor: str = "api",
) -> dict[str, Any]:
    """Extract an uploaded PDF, keeping a masked copy of it and never the original.

    The original stays in memory, up to ``api.upload_memory_mb``. What is written under ``uploads`` is a PDF rebuilt from
    the masked page images, and the artifact and audit log carry the original's SHA-256.
    Every upload is a new document, even when the same file is sent again.
    """
    from clauseiq import demo

    demo.refuse_uploads_if_read_only()
    name = Path(filename).name or "upload.pdf"
    stem = Path(name).stem if name.lower().endswith(".pdf") else name
    target = load_config().path_for("out") / "uploads" / f"{_upload_id(stem)}.pdf"
    return _extract(
        target, content=content, masked_copy=True, doc_type=doc_type,
        reference_name=reference_name, enqueue_result=enqueue_result, actor=actor,
    )


# ---------------------------------------------------------------------------
# Review queue
# ---------------------------------------------------------------------------

def queue_stats() -> dict[str, int]:
    from clauseiq.review import stats

    return stats()


def list_documents(status: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    from clauseiq.review import list_queue

    return [_queue_item_dict(i) for i in list_queue(status=status, limit=limit)]


def get_document(doc_id: str) -> dict[str, Any] | None:
    from clauseiq.review import get_item

    item = get_item(doc_id)
    return _queue_item_dict(item) if item else None


def _queue_item_dict(item: Any) -> dict[str, Any]:
    return {
        "doc_id": item.doc_id,
        "doc_type": item.doc_type,
        "document_confidence": item.document_confidence,
        "status": item.status,
        "review_reasons": item.review_reasons,
        "artifact": item.artifact,
        "created_ts": item.created_ts,
        "updated_ts": item.updated_ts,
        "reviewer": item.reviewer,
    }


def override(
    doc_id: str, field_name: str, new_value: str | None, *, actor: str, reason: str
) -> dict[str, Any]:
    from clauseiq import demo

    if demo.is_read_only():
        raise demo.ReadOnlyError(
            "reviewer actions are disabled on the public demo. The audit log is "
            "append-only by design, so entries made by visitors could not be "
            "cleaned up afterwards. The workflow is still visible: every form "
            "renders, and the recorded documents show what was flagged and why."
        )

    from clauseiq.review import override_field

    return _queue_item_dict(
        override_field(doc_id, field_name, new_value, actor=actor, reason=reason)
    )


def approve(doc_id: str, *, actor: str, reason: str | None = None) -> dict[str, Any]:
    from clauseiq import demo

    if demo.is_read_only():
        raise demo.ReadOnlyError(
            "reviewer actions are disabled on the public demo. The audit log is "
            "append-only by design, so entries made by visitors could not be "
            "cleaned up afterwards. The workflow is still visible: every form "
            "renders, and the recorded documents show what was flagged and why."
        )

    from clauseiq.review import approve as _approve

    return _queue_item_dict(_approve(doc_id, actor=actor, reason=reason))


def escalate(doc_id: str, *, actor: str, reason: str) -> dict[str, Any]:
    from clauseiq import demo

    if demo.is_read_only():
        raise demo.ReadOnlyError(
            "reviewer actions are disabled on the public demo. The audit log is "
            "append-only by design, so entries made by visitors could not be "
            "cleaned up afterwards. The workflow is still visible: every form "
            "renders, and the recorded documents show what was flagged and why."
        )

    from clauseiq.review import escalate as _escalate

    return _queue_item_dict(_escalate(doc_id, actor=actor, reason=reason))


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

def audit_entries(doc_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    from clauseiq.audit import read_entries

    return [
        {
            "id": e.id, "ts": e.ts, "actor": e.actor, "action": e.action,
            "doc_id": e.doc_id, "field_name": e.field_name,
            "old_value": e.old_value, "new_value": e.new_value, "reason": e.reason,
            "payload": e.payload, "prev_hash": e.prev_hash, "row_hash": e.row_hash,
        }
        for e in read_entries(doc_id=doc_id, limit=limit)
    ]


def verify_audit_chain() -> dict[str, Any]:
    from clauseiq.audit import verify_chain

    ok, message = verify_chain()
    return {"verified": ok, "message": message}


# ---------------------------------------------------------------------------
# Compliance Q&A
# ---------------------------------------------------------------------------

def ask(
    question: str, *, role: str = "analyst", channel: str = "api"
) -> dict[str, Any]:
    """Answer a compliance question, returning the answer and all retrieved evidence.

    The retrieved excerpts are included in full rather than by reference, so a remote
    caller can render the same evidence panel the in-process console does.
    """
    from clauseiq import demo

    if demo.is_enabled():
        recorded = demo.lookup_answer(question)
        if recorded is None:
            return demo.not_in_demo_answer(question)
        payload = dict(recorded)
        payload["replayed"] = True
        return payload

    from clauseiq.extract.backends import get_backend
    from clauseiq.rag.answer import answer_question

    result = answer_question(
        question, backend=get_backend(), role=role, channel=channel
    )
    payload = result.as_dict()
    payload["citations_detail"] = [
        {"doc_id": c.doc_id, "page": c.page, "index": c.index,
         "chunk_id": c.chunk_id, "resolved": c.resolved}
        for c in result.citations
    ]
    payload["evidence"] = [
        {
            "chunk_id": r.chunk.chunk_id,
            "doc_id": r.chunk.doc_id,
            "page": r.chunk.page,
            "index": r.chunk.index,
            "title": r.chunk.title,
            "heading": r.chunk.heading,
            "regulator": r.chunk.regulator,
            "effective_date": r.chunk.effective_date,
            "version": r.chunk.version,
            "text": r.chunk.text,
            "citation": r.chunk.citation,
            "similarity": round(r.similarity, 4),
            "fused_score": round(r.fused_score, 6),
            "rerank_score": r.rerank_score,
            "vector_rank": r.vector_rank,
            "bm25_rank": r.bm25_rank,
            "cited": r.chunk.chunk_id in set(result.cited_chunk_ids),
        }
        for r in result.retrieved
    ]
    return payload


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def metrics() -> dict[str, Any] | None:
    """The last evaluation run's metrics, or None if the evaluation has not been run."""
    path = load_config().path_for("out") / "metrics.json"
    if not path.exists():
        return None
    return json.loads(path.read_text())


def page_image(doc_id: str, page: int) -> Path | None:
    """Resolve a stored page image, for the review console's side-by-side view."""
    cfg = load_config()
    candidate = cfg.path_for("pages") / doc_id / f"page_{int(page):03d}.jpg"
    if candidate.exists():
        return candidate

    from clauseiq import demo

    return demo.page_image(doc_id, page) if demo.is_enabled() else None


def disk_usage() -> dict[str, Any]:
    cfg = load_config()
    out = {}
    for name in ("raw", "labels", "cache", "pages", "out", "chroma"):
        path = cfg.path_for(name)
        if not path.exists():
            out[name] = {"exists": False}
            continue
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        out[name] = {"exists": True, "bytes": total, "files":
                     sum(1 for f in path.rglob("*") if f.is_file())}
    usage = shutil.disk_usage(str(cfg.path_for("out").parent))
    out["_disk_free_bytes"] = usage.free
    return out
