"""PDF ingestion: text layer, rasterization, OCR fallback."""

from clauseiq.ingest.pdf import IngestedDocument, IngestedPage, ingest_pdf

__all__ = ["IngestedDocument", "IngestedPage", "ingest_pdf"]
