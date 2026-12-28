"""Hybrid retrieval: vector plus BM25, fused, then reranked.

Why both retrievers. Dense embeddings match paraphrase, which is what a user's question
usually is. BM25 matches exact terms, which is what regulatory language usually is: a user
asking about "Verhoeff" or "IFSC" needs the literal token, and a dense model will happily
return something merely topical. Neither alone is adequate here.

Fusion is Reciprocal Rank Fusion rather than a weighted sum of scores. Cosine similarity
and BM25 scores are on different, corpus-dependent scales, so a weighted sum needs
normalisation constants that silently rot as the corpus changes. RRF uses only ranks, has
one parameter, and does not care about scale.

The reranker is then the component that decides *whether there is an answer at all*. Its
score gates the insufficient-evidence path, which is the behaviour that makes this system
safe to put in front of a compliance officer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.rag.corpus import Chunk
from clauseiq.rag.index import Index, embed, load_index, tokenise

log = get_logger("clauseiq.rag.retrieve")


@dataclass
class Retrieved:
    chunk: Chunk
    score: float                  # ordering score: reranker when usable, else fused
    vector_rank: int | None = None
    bm25_rank: int | None = None
    fused_score: float = 0.0
    rerank_score: float | None = None
    # Cosine similarity between the question and this chunk, from the bi-encoder.
    # This is the signal the insufficient-evidence gate uses: it is bounded in [0, 1],
    # independent of corpus size, and produced by a component verified to work here.
    similarity: float = 0.0

    @property
    def citation(self) -> str:
        return self.chunk.citation


_RERANKER_DISABLED: list[str] = []


def _reranker_usable() -> bool:
    return not _RERANKER_DISABLED


def _disable_reranker(why: str) -> None:
    """Turn the reranker off for this process, once, loudly."""
    if not _RERANKER_DISABLED:
        _RERANKER_DISABLED.append(why)
        log.warning(
            "reranking disabled: %s. Results are ordered by Reciprocal Rank Fusion "
            "instead. The insufficient-evidence gate is unaffected: it uses bi-encoder "
            "cosine similarity, not the reranker.", why,
        )


@lru_cache(maxsize=2)
def _reranker(model_name: str):
    from sentence_transformers import CrossEncoder

    log.info("loading reranker %s", model_name)
    return CrossEncoder(model_name, device="cpu", max_length=512)


def _vector_search(
    index: Index, question: str, k: int
) -> tuple[list[str], dict[str, float]]:
    """Return the top-k ids plus cosine similarity for every chunk scored.

    Similarities are collected for the whole collection, not just the top k, so that a
    chunk surfaced by BM25 alone still has one for the evidence gate. At this corpus size
    that is free; a corpus large enough for it to matter would score the fused candidate
    set in a second pass instead.
    """
    vector = embed([question], index.embed_model)[0]
    total = max(1, index.collection.count())
    result = index.collection.query(
        query_embeddings=[vector], n_results=total, include=["distances"]
    )
    ids = list((result.get("ids") or [[]])[0])
    distances = list((result.get("distances") or [[]])[0])
    # Chroma is configured for cosine space, where distance = 1 - cosine similarity.
    similarities = {
        cid: max(0.0, min(1.0, 1.0 - float(d))) for cid, d in zip(ids, distances)
    }
    return ids[:k], similarities


def _bm25_search(index: Index, question: str, k: int) -> list[str]:
    scores = index.bm25.get_scores(tokenise(question))
    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    return [index.chunks[i].chunk_id for i in ranked[:k] if scores[i] > 0]


def reciprocal_rank_fusion(
    rankings: list[list[str]], k: int = 60
) -> dict[str, float]:
    """Fuse ranked id lists. Score is the sum of ``1 / (k + rank)`` across lists."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused


def retrieve(
    question: str, *, index: Index | None = None, top_k: int | None = None,
    use_reranker: bool | None = None,
) -> list[Retrieved]:
    """Retrieve the chunks most likely to answer ``question``."""
    cfg = load_config()
    index = index or load_index()
    k_vec = int(cfg.get("rag.top_k_vector"))
    k_bm25 = int(cfg.get("rag.top_k_bm25"))
    rrf_k = int(cfg.get("rag.rrf_k", 60))
    k_final = top_k or int(cfg.get("rag.top_k_final"))
    want_rerank = bool(cfg.get("rag.rerank_enabled", True)) if use_reranker is None \
        else use_reranker

    if not question or not question.strip():
        return []

    vector_ids, similarities = _vector_search(index, question, k_vec)
    bm25_ids = _bm25_search(index, question, k_bm25)
    fused = reciprocal_rank_fusion([vector_ids, bm25_ids], k=rrf_k)
    if not fused:
        return []

    by_id = index.by_id
    vector_pos = {cid: i + 1 for i, cid in enumerate(vector_ids)}
    bm25_pos = {cid: i + 1 for i, cid in enumerate(bm25_ids)}

    candidates = [
        Retrieved(
            chunk=by_id[cid], score=score, fused_score=score,
            vector_rank=vector_pos.get(cid), bm25_rank=bm25_pos.get(cid),
            similarity=similarities.get(cid, 0.0),
        )
        for cid, score in sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
        if cid in by_id
    ]

    # Rerank a wider slate than we return: fusion is recall-oriented, the cross-encoder
    # supplies the precision, and giving it only the final count wastes it.
    slate = candidates[: max(k_final * 3, k_final)]

    if want_rerank and slate and _reranker_usable():
        try:
            model = _reranker(str(cfg.get("rag.rerank_model")))
            pairs = [(question, c.chunk.text) for c in slate]
            raw_scores = [float(x) for x in model.predict(pairs, show_progress_bar=False)]
            if any(math.isnan(x) for x in raw_scores):
                # Observed on this platform: this cross-encoder returns NaN for every
                # pair although its weights are clean. A NaN ordering score would also
                # silently defeat any comparison it took part in, so the reranker is
                # disabled for the process rather than half-trusted.
                _disable_reranker("the reranker returned NaN scores")
            else:
                for candidate, raw in zip(slate, raw_scores):
                    candidate.rerank_score = 1.0 / (1.0 + math.exp(-raw))
                    candidate.score = candidate.rerank_score
                slate.sort(key=lambda c: c.score, reverse=True)
        except Exception as exc:
            _disable_reranker(f"the reranker raised {type(exc).__name__}: {exc}")

    return slate[:k_final]


def evidence_score(results: list[Retrieved]) -> float:
    """The signal the insufficient-evidence gate compares against its threshold.

    Deliberately the bi-encoder cosine similarity rather than the reranker score. The gate
    is the safety-critical component of this pipeline, so it rests on a bounded signal from
    a component verified to work, and keeps working unchanged when the reranker is
    unavailable. Reranking affects the order results are shown in; it does not decide
    whether an answer is attempted.
    """
    return max((r.similarity for r in results), default=0.0)


def format_excerpts(results: list[Retrieved]) -> str:
    """Render retrieved chunks for the prompt, headed by the citation to copy."""
    blocks = []
    for r in results:
        c = r.chunk
        header = (
            f"[{c.doc_id}, page {c.page}, chunk {c.index}] "
            f"{c.title}" + (f" - {c.heading}" if c.heading else "")
        )
        if c.effective_date:
            header += f" (effective {c.effective_date}, v{c.version})"
        blocks.append(f"{header}\n{c.text}")
    return "\n\n".join(blocks)
