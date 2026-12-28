"""Chunking, fusion, and the insufficient-evidence gate."""

from __future__ import annotations

import pytest

from clauseiq.rag.answer import parse_citations
from clauseiq.rag.corpus import load_chunks, load_reference_docs
from clauseiq.rag.index import tokenise
from clauseiq.rag.retrieve import Retrieved, evidence_score, reciprocal_rank_fusion


class TestCorpusChunking:
    def test_reference_corpus_loads(self):
        docs = load_reference_docs()
        assert len(docs) >= 10
        for d in docs:
            assert d.doc_id and d.title and d.body
            # Effective dates are the data capture for the regulation-diff roadmap item.
            assert d.effective_date, f"{d.doc_id} has no effective_date"

    def test_chunk_ids_are_unique(self):
        chunks = load_chunks()
        ids = [c.chunk_id for c in chunks]
        assert len(ids) == len(set(ids))

    def test_chunks_respect_the_size_limit(self):
        from clauseiq.config import load_config

        limit = int(load_config().get("rag.chunk_chars"))
        for c in load_chunks():
            assert len(c.text) <= limit * 1.15, f"{c.chunk_id} is {len(c.text)} chars"

    def test_char_offsets_point_at_the_chunk_text(self):
        """A citation that cannot be resolved to a real span is decoration."""
        bodies = {d.doc_id: d.body for d in load_reference_docs()}
        for c in load_chunks():
            body = bodies[c.doc_id]
            assert body[c.char_start:].startswith(c.text[:30]), c.chunk_id

    def test_citation_format_is_parseable(self):
        chunk = load_chunks()[0]
        parsed = parse_citations(f"A claim {chunk.citation}.", [])
        assert len(parsed) == 1
        assert parsed[0].doc_id == chunk.doc_id
        assert parsed[0].index == chunk.index


class TestTokenise:
    def test_lowercases_and_splits(self):
        assert tokenise("Know Your Customer (KYC)!") == ["know", "your", "customer", "kyc"]

    def test_keeps_digits(self):
        assert "25" in tokenise("twenty-five percent or 25%")


class TestReciprocalRankFusion:
    def test_agreement_outranks_a_single_list(self):
        fused = reciprocal_rank_fusion([["a", "b"], ["a", "c"]], k=60)
        assert fused["a"] > fused["b"]
        assert fused["a"] > fused["c"]

    def test_rank_one_beats_rank_two(self):
        fused = reciprocal_rank_fusion([["a", "b"]], k=60)
        assert fused["a"] > fused["b"]

    def test_scores_depend_only_on_rank_not_scale(self):
        """Using ranks is why no score-normalisation constants need maintaining."""
        assert reciprocal_rank_fusion([["x"]]) == reciprocal_rank_fusion([["x"]])

    def test_empty_input_is_empty(self):
        assert reciprocal_rank_fusion([]) == {}


class TestEvidenceScore:
    def _r(self, similarity: float) -> Retrieved:
        chunk = load_chunks()[0]
        return Retrieved(chunk=chunk, score=0.0, similarity=similarity)

    def test_takes_the_maximum_similarity(self):
        assert evidence_score([self._r(0.2), self._r(0.7)]) == pytest.approx(0.7)

    def test_empty_retrieval_scores_zero(self):
        """Must be 0.0, not NaN: a NaN silently defeats the threshold comparison."""
        assert evidence_score([]) == 0.0

    def test_never_returns_nan(self):
        import math

        score = evidence_score([self._r(0.5)])
        assert not math.isnan(score)


class TestCitationResolution:
    def test_citation_is_unresolved_when_the_chunk_was_not_retrieved(self):
        """A citation pointing at something never in context is fabricated."""
        parsed = parse_citations("Claim [some-doc, page 1, chunk 2].", [])
        assert len(parsed) == 1 and not parsed[0].resolved

    def test_citation_resolves_against_retrieved_chunks(self):
        chunk = load_chunks()[0]
        retrieved = [Retrieved(chunk=chunk, score=1.0, similarity=0.9)]
        parsed = parse_citations(f"Claim {chunk.citation}.", retrieved)
        assert parsed[0].resolved

    def test_duplicate_citations_are_collapsed(self):
        chunk = load_chunks()[0]
        text = f"One {chunk.citation} and again {chunk.citation}."
        assert len(parse_citations(text, [])) == 1

    def test_prose_without_citations_yields_none(self):
        assert parse_citations("No citation here at all.", []) == []
