"""Real public documents, in an index of their own.

The Q&A was built on 15 short Markdown summaries. This loader lets the same Q&A read PDFs from
insurers, lenders and regulators without touching that corpus: other folder, other index, other
collection. Search, the evidence threshold, the prompt and the model are shared and unchanged.

**A citation is a real page.** Each page is split on its own, so a chunk never spans two and
"page 7" means page 7 of the PDF. The summaries have no pages and estimate them.

Which documents are used, and which pages, is decided in ``data/public_docs/sources.json``. A
file whose fingerprint differs from the one recorded there is refused, because the questions
were written against that exact file.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.ingest.hindi_text import line_text, page_lines
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import redact_aadhaar_in_text
from clauseiq.rag.corpus import Chunk
from clauseiq.rag.index import Index, embed, tokenise

log = get_logger("clauseiq.rag.public_docs")

COLLECTION = "clauseiq_public_docs"
OCR_READING = "OCR words with stored figures"


@dataclass
class PublicDoc:
    """One document in use, as recorded in the source list."""

    doc_id: str
    title: str
    regulator: str
    path: Path
    sha256: str
    first_page: int
    last_page: int
    hindi: bool
    effective_date: str
    version: str


def load_public_docs(sources: Path | None = None, folder: Path | None = None) -> list[PublicDoc]:
    """The documents marked "in use", after checking that each file is the recorded one."""
    cfg = load_config()
    sources = sources or cfg.path_for("public_docs_sources")
    folder = folder or cfg.path_for("public_docs_pdf")
    docs = []
    for entry in json.loads(sources.read_text(encoding="utf-8"))["documents"]:
        if entry["status"] != "in use":
            continue
        path = folder / entry["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise RuntimeError(f"{entry['file']} is not the file recorded in {sources.name}")
        first, last = entry.get("pages_used") or [1, entry["pages"]]
        # Only a date the publisher calls effective is passed on as one. An upload date is not.
        effective = entry["date"] if "effective" in entry["date_is"] else ""
        docs.append(PublicDoc(
            doc_id=path.stem, title=f"{entry['publisher']}: {entry['title']}",
            regulator=entry["publisher"], path=path, sha256=entry["sha256"],
            first_page=first, last_page=last, hindi=entry.get("reading") == OCR_READING,
            effective_date=effective, version=entry["version"].removeprefix("Version "),
        ))
    return docs


def _without_footnote_marks(page: Any) -> Any:
    """Drop small raised digits, which would otherwise join the figure before them.

    One Key Facts Statement prints 23,274 with a footnote 9, which reads as 23,2749.
    """
    marks = set()
    before = None
    for char in page.chars:
        if char["text"].isdigit() and before is not None:
            smaller = char["size"] < 0.8 * before["size"]
            raised = char["bottom"] < before["bottom"] - 0.1 * before["size"]
            if smaller and raised:
                marks.add(id(char))
                continue
        if not char["text"].isspace():
            before = char
    keep = {(c["x0"], c["top"], c["text"]) for c in page.chars if id(c) in marks}
    return page.filter(
        lambda o: o.get("object_type") != "char" or (o["x0"], o["top"], o["text"]) not in keep)


def read_pages(doc: PublicDoc, ocr_folder: Path | None = None) -> dict[int, list[str]]:
    """The printed lines of each page in use, keyed by the PDF's own page number."""
    wanted = range(doc.first_page, doc.last_page + 1)
    content = doc.path.read_bytes()
    pages: dict[int, list[str]] = {}
    if doc.hindi:
        import pymupdf

        folder = (ocr_folder or load_config().path_for("public_docs_ocr")) / doc.doc_id
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            for n in wanted:
                pages[n] = [line_text(line) for line in page_lines(pdf[n - 1], n, folder)]
    else:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for n in wanted:
                text = _without_footnote_marks(pdf.pages[n - 1]).extract_text() or ""
                pages[n] = text.splitlines()
    return _without_repeats({n: _clean(lines) for n, lines in pages.items()})


def _clean(lines: list[str]) -> list[str]:
    """Aadhaar masked, bullet glyphs made ordinary, spacing evened out, empty lines dropped."""
    text = (redact_aadhaar_in_text("\n".join(lines)) or "").replace("\uf0b7", "•")
    text = re.sub(r"[\ue000-\uf8ff]", " ", text)
    return [line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line]


def _without_repeats(pages: dict[int, list[str]]) -> dict[int, list[str]]:
    """Drop page headers and footers: lines that differ only in their digits from page to page."""
    cfg = load_config()
    if len(pages) < int(cfg.get("public_docs.repeats_min_pages")):
        return pages
    shape = lambda line: re.sub(r"\d+", "#", line)  # noqa: E731
    seen = Counter(s for lines in pages.values() for s in {shape(line) for line in lines})
    limit = float(cfg.get("public_docs.repeated_line_share")) * len(pages)
    return {n: [line for line in lines if seen[shape(line)] < limit]
            for n, lines in pages.items()}


def split_page(lines: list[str], limit: int, overlap: int) -> list[str]:
    """Pack whole printed lines up to ``limit`` characters, repeating a few between parts.

    A table row stays on its own line, so a fee is never cut off from the row it belongs to.
    """
    parts: list[list[str]] = []
    current: list[str] = []
    size = lambda some: sum(len(line) + 1 for line in some)  # noqa: E731
    for line in lines:
        if current and size(current) + len(line) > limit:
            parts.append(current)
            tail: list[str] = []
            for earlier in reversed(current):
                if size(tail) + len(earlier) + 1 > overlap:
                    break
                tail.insert(0, earlier)
            current = tail if size(tail) + len(line) <= limit else []
        current.append(line)
    if current:
        parts.append(current)
    return ["\n".join(part) for part in parts]


def chunk_public_doc(doc: PublicDoc, pages: dict[int, list[str]]) -> list[Chunk]:
    """Chunks of one document. Each starts with the document's name.

    A customer names the company; a table of fees in the middle of a PDF does not. Without the
    name, nine companies' fee tables look alike to the search.
    """
    cfg = load_config()
    limit, overlap = int(cfg.get("rag.chunk_chars")), int(cfg.get("rag.chunk_overlap"))
    chunks: list[Chunk] = []
    for number, lines in sorted(pages.items()):
        for part in split_page(lines, limit - len(doc.title) - 1, overlap):
            index = len(chunks) + 1
            chunks.append(Chunk(
                chunk_id=f"{doc.doc_id}#{index}", doc_id=doc.doc_id, page=number, index=index,
                text=f"{doc.title}\n{part}", title=doc.title, regulator=doc.regulator,
                effective_date=doc.effective_date, version=doc.version,
            ))
    return chunks


def load_public_chunks() -> list[Chunk]:
    chunks = [c for doc in load_public_docs() for c in chunk_public_doc(doc, read_pages(doc))]
    log.info("public documents: %d chunk(s)", len(chunks))
    return chunks


def build_public_index(chunks: list[Chunk] | None = None, folder: Path | None = None) -> Index:
    """Embed the documents into their own index. Refuses to replace one that exists."""
    from clauseiq.rag.index import _chroma_client

    cfg = load_config()
    folder = folder or cfg.path_for("public_docs_index")
    if (folder / "chunks.json").exists():
        raise RuntimeError(f"an index already exists in {folder}; it is not replaced")
    chunks = load_public_chunks() if chunks is None else chunks
    folder.mkdir(parents=True, exist_ok=True)
    model = str(cfg.get("rag.embed_model"))
    collection = _chroma_client(folder).get_or_create_collection(
        name=COLLECTION, metadata={"hnsw:space": "cosine", "embed_model": model})
    collection.add(
        ids=[c.chunk_id for c in chunks], documents=[c.text for c in chunks],
        embeddings=embed([c.text for c in chunks], model),
        metadatas=[c.to_metadata() for c in chunks])
    (folder / "chunks.json").write_text(
        json.dumps([vars(c) for c in chunks], indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return _open(folder)


@lru_cache(maxsize=1)
def load_public_index() -> Index:
    """Open the saved index. Never builds one, so a run cannot start on a half-made index."""
    return _open(load_config().path_for("public_docs_index"))


def _open(folder: Path) -> Index:
    from rank_bm25 import BM25Okapi

    from clauseiq.rag.index import _chroma_client

    chunks = [Chunk(**c) for c in json.loads((folder / "chunks.json").read_text(encoding="utf-8"))]
    collection = _chroma_client(folder).get_collection(COLLECTION)
    if collection.count() != len(chunks):
        raise RuntimeError(f"the index holds {collection.count()} chunks, not {len(chunks)}")
    return Index(chunks=chunks, collection=collection,
                 bm25=BM25Okapi([tokenise(c.text) for c in chunks]),
                 embed_model=str(load_config().get("rag.embed_model")))
