"""Cited answers, with an explicit refusal path.

Two guards stand between a question and an answer.

**Before the model runs**, the top reranker score is compared to
``rag.min_evidence_score``. If the corpus plainly does not cover the question, the refusal
is returned without spending a model call on it. The decision is deterministic and cannot
be talked out of by a persuasive-sounding generation.

**After the model runs**, every inline citation is parsed and resolved against the chunks
actually retrieved. A citation pointing at something that was never in context is a
fabrication, and it is reported rather than displayed as though it were a source. This is
the check that makes the citations worth anything: a citation nobody verifies is just
formatting.

Queries are logged with the asking role and channel. Nothing in the MVP uses that; it is
the data capture for the voice-first-agent and federated-benchmark roadmap items.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import redact_aadhaar_in_text
from clauseiq.prompts import load_prompt
from clauseiq.rag.index import Index
from clauseiq.rag.retrieve import Retrieved, evidence_score, format_excerpts, retrieve

log = get_logger("clauseiq.rag.answer")

ANSWER_PROMPT = "rag_answer_v1"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"

_CITATION = re.compile(
    r"\[\s*([A-Za-z0-9\-_.]+)\s*,\s*page\s*(\d+)\s*,\s*chunk\s*(\d+)\s*\]",
    re.IGNORECASE,
)


@dataclass
class Citation:
    doc_id: str
    page: int
    index: int
    resolved: bool = False        # did this point at a chunk actually retrieved?

    @property
    def chunk_id(self) -> str:
        return f"{self.doc_id}#{self.index}"

    def __str__(self) -> str:
        return f"[{self.doc_id}, page {self.page}, chunk {self.index}]"


@dataclass
class Answer:
    question: str
    text: str
    insufficient: bool
    citations: list[Citation] = field(default_factory=list)
    retrieved: list[Retrieved] = field(default_factory=list)
    top_score: float = 0.0
    model: str = ""
    prompt_version: str = ""
    latency_s: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit: bool = False
    gated_before_model: bool = False
    error: str | None = None

    @property
    def unresolved_citations(self) -> list[Citation]:
        """Citations that do not correspond to any retrieved chunk."""
        return [c for c in self.citations if not c.resolved]

    @property
    def cited_chunk_ids(self) -> list[str]:
        return [c.chunk_id for c in self.citations if c.resolved]

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "answer": self.text,
            "insufficient": self.insufficient,
            "citations": [str(c) for c in self.citations],
            "resolved_citations": self.cited_chunk_ids,
            "unresolved_citations": [str(c) for c in self.unresolved_citations],
            "retrieved": [r.chunk.chunk_id for r in self.retrieved],
            "top_score": round(self.top_score, 4),
            "model": self.model,
            "prompt_version": self.prompt_version,
            "latency_s": round(self.latency_s, 3),
            "gated_before_model": self.gated_before_model,
            "error": self.error,
        }


def parse_citations(text: str, retrieved: list[Retrieved]) -> list[Citation]:
    """Extract citations and mark which resolve to a retrieved chunk."""
    available = {r.chunk.chunk_id for r in retrieved}
    seen: set[tuple[str, int, int]] = set()
    out: list[Citation] = []
    for m in _CITATION.finditer(text or ""):
        doc_id, page, index = m.group(1), int(m.group(2)), int(m.group(3))
        key = (doc_id, page, index)
        if key in seen:
            continue
        seen.add(key)
        citation = Citation(doc_id=doc_id, page=page, index=index)
        citation.resolved = citation.chunk_id in available
        out.append(citation)
    return out


def answer_question(
    question: str,
    *,
    backend: Any | None = None,
    role: str = "analyst",
    channel: str = "console",
    log_query: bool = True,
    index: Index | None = None,
) -> Answer:
    """Answer a compliance question over the reference corpus, or over ``index`` if given."""
    # Masked before anything else sees it: the prompt, the cached reply and the audit log.
    question = redact_aadhaar_in_text(question) or ""
    cfg = load_config()
    min_evidence = float(cfg.get("rag.min_evidence_score"))
    prompt = load_prompt(ANSWER_PROMPT)
    started = time.perf_counter()

    if backend is None:
        from clauseiq.extract.backends import get_backend

        backend = get_backend()

    results = retrieve(question) if index is None else retrieve(question, index=index)
    # Cosine similarity, not the reranker score. See retrieve.evidence_score.
    top_score = evidence_score(results)

    out = Answer(
        question=question, text="", insufficient=False, retrieved=results,
        top_score=top_score, model=backend.model, prompt_version=prompt.id,
    )

    if not results or top_score < min_evidence:
        out.insufficient = True
        out.gated_before_model = True
        out.text = (
            f"{INSUFFICIENT}\n"
            "The reference corpus does not contain material close enough to this question "
            f"to answer it (best evidence score {top_score:.2f}, threshold "
            f"{min_evidence:.2f}). Consult the source instrument rather than treating this "
            "as a negative finding."
        )
        out.latency_s = time.perf_counter() - started
        _log_query(out, role, channel, log_query)
        return out

    rendered = prompt.render(excerpts=format_excerpts(results), question=question)
    response = backend.generate_text(rendered, cache_key_extra="rag")

    out.latency_s = time.perf_counter() - started
    out.prompt_tokens = response.prompt_tokens
    out.completion_tokens = response.completion_tokens
    out.cache_hit = response.cache_hit

    if not response.ok:
        out.error = response.error
        out.insufficient = True
        out.text = f"{INSUFFICIENT}\nThe model call failed: {response.error}"
        _log_query(out, role, channel, log_query)
        return out

    out.text = (response.text or "").strip()
    out.insufficient = INSUFFICIENT in out.text.upper()
    out.citations = parse_citations(out.text, results)

    if not out.insufficient and not out.citations:
        # An uncited answer violates the one rule that makes this system trustworthy.
        # Surface it rather than presenting unsourced text as sourced.
        out.error = "the model produced an answer with no citations"
        log.warning("uncited answer for %r", question[:80])

    if out.unresolved_citations:
        log.warning(
            "answer cited %d chunk(s) that were not retrieved: %s",
            len(out.unresolved_citations),
            ", ".join(str(c) for c in out.unresolved_citations),
        )

    _log_query(out, role, channel, log_query)
    return out


def _log_query(answer: Answer, role: str, channel: str, enabled: bool) -> None:
    """Record the query. Data capture for the voice-agent and benchmark roadmap items."""
    if not enabled:
        return
    try:
        from clauseiq.audit.log import append

        append(
            "query", actor=f"{role}:{channel}", reason=None,
            payload={
                "question": answer.question,
                "role": role, "channel": channel,
                "insufficient": answer.insufficient,
                "gated_before_model": answer.gated_before_model,
                "top_score": round(answer.top_score, 4),
                "n_retrieved": len(answer.retrieved),
                "n_citations": len(answer.citations),
                "n_unresolved": len(answer.unresolved_citations),
                "model": answer.model,
                "prompt_version": answer.prompt_version,
                "latency_s": round(answer.latency_s, 3),
            },
        )
    except Exception as exc:
        log.debug("query logging failed: %s", exc)
