"""Index construction: local embeddings into ChromaDB, plus a lexical index.

Embeddings are computed with a local sentence-transformers model and passed to ChromaDB
explicitly, rather than letting Chroma use its bundled default. Two reasons: the embedding
model becomes an explicit, recorded choice instead of an implicit one, and Chroma's default
would otherwise download its own ONNX model, which contradicts the project's offline
premise.

BM25 is rebuilt in memory at load time rather than persisted. At corpus scale it costs
milliseconds, and a stale lexical index that disagrees with the vector index is a failure
mode worth designing out entirely.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger
from clauseiq.rag.corpus import Chunk, load_chunks

log = get_logger("clauseiq.rag.index")

COLLECTION = "clauseiq_reference"
_TOKEN = re.compile(r"[a-z0-9]+")


def tokenise(text: str) -> list[str]:
    """Lowercase alphanumeric tokens. Shared by indexing and querying, so they agree."""
    return _TOKEN.findall((text or "").lower())


@lru_cache(maxsize=2)
def _embedder(model_name: str):
    from sentence_transformers import SentenceTransformer

    log.info("loading embedding model %s", model_name)
    return SentenceTransformer(model_name, device="cpu")


def embed(texts: list[str], model_name: str | None = None) -> list[list[float]]:
    cfg = load_config()
    model = _embedder(model_name or str(cfg.get("rag.embed_model")))
    vectors = model.encode(
        texts, batch_size=16, show_progress_bar=False, normalize_embeddings=True
    )
    return [v.tolist() for v in vectors]


@dataclass
class Index:
    chunks: list[Chunk]
    collection: Any
    bm25: Any
    embed_model: str

    @property
    def by_id(self) -> dict[str, Chunk]:
        return {c.chunk_id: c for c in self.chunks}


def _chroma_client(path: Path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(
        path=str(path), settings=Settings(anonymized_telemetry=False, allow_reset=True)
    )


def _chunks_path() -> Path:
    return load_config().path_for("chroma") / "chunks.json"


def build_index(force: bool = False) -> Index:
    """Embed the reference corpus and persist it. Rebuilds from scratch when ``force``."""
    cfg = load_config()
    chroma_path = cfg.path_for("chroma")
    chroma_path.mkdir(parents=True, exist_ok=True)
    embed_model = str(cfg.get("rag.embed_model"))

    chunks = load_chunks()
    if not chunks:
        raise RuntimeError("the reference corpus is empty; nothing to index")

    client = _chroma_client(chroma_path)
    if force:
        try:
            client.delete_collection(COLLECTION)
        except Exception:
            pass
    collection = client.get_or_create_collection(
        name=COLLECTION, metadata={"hnsw:space": "cosine", "embed_model": embed_model}
    )

    existing = collection.count()
    if existing and not force:
        log.info("collection already holds %d chunk(s); pass force=True to rebuild", existing)
    else:
        log.info("embedding %d chunk(s) with %s", len(chunks), embed_model)
        vectors = embed([c.text for c in chunks], embed_model)
        collection.add(
            ids=[c.chunk_id for c in chunks],
            documents=[c.text for c in chunks],
            embeddings=vectors,
            metadatas=[c.to_metadata() for c in chunks],
        )

    _chunks_path().write_text(
        json.dumps([c.__dict__ for c in chunks], indent=2, ensure_ascii=False) + "\n"
    )

    from rank_bm25 import BM25Okapi

    bm25 = BM25Okapi([tokenise(c.text) for c in chunks])
    log.info("index ready: %d chunk(s)", collection.count())
    return Index(chunks=chunks, collection=collection, bm25=bm25, embed_model=embed_model)


@lru_cache(maxsize=1)
def load_index() -> Index:
    """Load the persisted index, building it if it is missing. Cached per process."""
    cfg = load_config()
    chroma_path = cfg.path_for("chroma")
    embed_model = str(cfg.get("rag.embed_model"))

    chunks_file = _chunks_path()
    if not chroma_path.exists() or not chunks_file.exists():
        log.info("no index found; building it")
        return build_index()

    client = _chroma_client(chroma_path)
    try:
        collection = client.get_collection(COLLECTION)
    except Exception:
        log.info("collection missing; rebuilding")
        return build_index(force=True)

    raw = json.loads(chunks_file.read_text())
    chunks = [Chunk(**c) for c in raw]
    if collection.count() != len(chunks):
        log.warning(
            "index holds %d chunk(s) but %d are on disk; rebuilding to keep them in step",
            collection.count(), len(chunks),
        )
        return build_index(force=True)

    from rank_bm25 import BM25Okapi

    bm25 = BM25Okapi([tokenise(c.text) for c in chunks])
    return Index(chunks=chunks, collection=collection, bm25=bm25, embed_model=embed_model)
