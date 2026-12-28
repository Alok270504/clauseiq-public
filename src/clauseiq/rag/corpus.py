"""Reference corpus loading and chunking.

Chunks carry a stable identity ``(doc_id, page, chunk_index)`` because that triple is the
citation a compliance officer has to be able to follow back to a source. A citation that
cannot be resolved to a specific span is decoration.

``effective_date`` and ``version`` are carried through from each document's front matter.
Nothing in the MVP uses them; they are the data capture for the regulation-diff roadmap
item, which would need to know which version of which rule a stored answer relied on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clauseiq.config import load_config
from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.rag.corpus")

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class ReferenceDoc:
    doc_id: str
    title: str
    regulator: str
    instrument: str
    effective_date: str
    version: str
    topics: list[str]
    body: str
    path: str


@dataclass
class Chunk:
    """One retrievable span."""

    chunk_id: str                 # "<doc_id>#<index>", unique across the corpus
    doc_id: str
    page: int
    index: int
    text: str
    heading: str = ""
    title: str = ""
    regulator: str = ""
    effective_date: str = ""
    version: str = ""
    char_start: int = 0

    @property
    def citation(self) -> str:
        """The inline form the model is asked to emit and the console resolves."""
        return f"[{self.doc_id}, page {self.page}, chunk {self.index}]"

    def to_metadata(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id, "page": self.page, "index": self.index,
            "heading": self.heading, "title": self.title, "regulator": self.regulator,
            "effective_date": self.effective_date, "version": self.version,
            "char_start": self.char_start,
        }


def _parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Parse the small YAML subset used in the reference files."""
    m = _FRONT_MATTER.match(text)
    if not m:
        return {}, text
    meta: dict[str, Any] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        value = value.strip().strip('"').strip("'")
        if value.startswith("[") and value.endswith("]"):
            meta[key.strip()] = [
                v.strip() for v in value[1:-1].split(",") if v.strip()
            ]
        else:
            meta[key.strip()] = value
    return meta, text[m.end():]


def load_reference_docs(directory: Path | None = None) -> list[ReferenceDoc]:
    cfg = load_config()
    directory = directory or cfg.path_for("reference")
    docs: list[ReferenceDoc] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        meta, body = _parse_front_matter(path.read_text())
        docs.append(
            ReferenceDoc(
                doc_id=str(meta.get("doc_id") or path.stem),
                title=str(meta.get("title") or path.stem),
                regulator=str(meta.get("regulator") or ""),
                instrument=str(meta.get("instrument") or ""),
                effective_date=str(meta.get("effective_date") or ""),
                version=str(meta.get("version") or ""),
                topics=list(meta.get("topics") or []),
                body=body.strip(),
                path=str(path),
            )
        )
    log.debug("loaded %d reference document(s) from %s", len(docs), directory)
    return docs


def _nearest_heading(body: str, offset: int) -> str:
    """The most recent markdown heading at or before ``offset``."""
    heading = ""
    for m in re.finditer(r"^#{1,4}\s+(.*)$", body[:offset + 1], re.MULTILINE):
        heading = m.group(1).strip()
    return heading


def chunk_document(
    doc: ReferenceDoc, *, chunk_chars: int, overlap: int, chars_per_page: int
) -> list[Chunk]:
    """Split on paragraph boundaries, packing up to ``chunk_chars`` per chunk.

    Paragraph-aligned rather than fixed-width: these documents argue in paragraphs, and
    cutting mid-sentence produces chunks that retrieve well and read badly, which shows up
    as a citation a human opens and does not believe.
    """
    body = doc.body
    paragraphs = [p for p in re.split(r"\n\s*\n", body) if p.strip()]

    chunks: list[Chunk] = []
    buffer: list[str] = []
    buffer_len = 0
    search_from = 0

    def flush() -> None:
        nonlocal buffer, buffer_len, search_from
        if not buffer:
            return
        text = "\n\n".join(buffer).strip()
        if not text:
            buffer, buffer_len = [], 0
            return
        start = body.find(buffer[0], search_from)
        if start < 0:
            start = search_from
        search_from = start + 1
        index = len(chunks) + 1
        chunks.append(
            Chunk(
                chunk_id=f"{doc.doc_id}#{index}",
                doc_id=doc.doc_id,
                page=start // max(1, chars_per_page) + 1,
                index=index,
                text=text,
                heading=_nearest_heading(body, start),
                title=doc.title,
                regulator=doc.regulator,
                effective_date=doc.effective_date,
                version=doc.version,
                char_start=start,
            )
        )
        # Carry the tail paragraph forward as overlap so a fact split across a boundary
        # is still retrievable from one chunk.
        if overlap > 0 and len(buffer) > 1 and len(buffer[-1]) <= overlap:
            buffer, buffer_len = [buffer[-1]], len(buffer[-1])
        else:
            buffer, buffer_len = [], 0

    for para in paragraphs:
        if buffer_len and buffer_len + len(para) > chunk_chars:
            flush()
        buffer.append(para)
        buffer_len += len(para)
    flush()

    return chunks


def load_chunks(directory: Path | None = None) -> list[Chunk]:
    """Load and chunk the whole reference corpus."""
    cfg = load_config()
    chunk_chars = int(cfg.get("rag.chunk_chars"))
    overlap = int(cfg.get("rag.chunk_overlap"))
    chars_per_page = int(cfg.get("rag.chars_per_page", 1800))

    chunks: list[Chunk] = []
    for doc in load_reference_docs(directory):
        chunks.extend(
            chunk_document(
                doc, chunk_chars=chunk_chars, overlap=overlap,
                chars_per_page=chars_per_page,
            )
        )
    log.info("corpus: %d chunk(s)", len(chunks))
    return chunks
