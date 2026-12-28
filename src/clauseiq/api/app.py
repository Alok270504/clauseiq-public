"""The ClauseIQ HTTP API.

A thin transport layer over ``clauseiq.service``. Every route maps to one service call;
there is no business logic here, which is what keeps the console's local mode and its
remote mode behaviourally identical.

Run it with::

    make api                 # uvicorn on :8000, reload enabled
    uvicorn clauseiq.api.app:app --reload

Interactive documentation is at ``/docs`` (Swagger) and ``/redoc``, generated from these
route signatures rather than maintained separately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.formparsers import MultiPartParser

from clauseiq import __version__, demo, service
from clauseiq.api import access
from clauseiq.api.models import (
    ApproveRequest, EscalateRequest, ExtractCorpusRequest, OverrideRequest,
    QuestionRequest,
)
from clauseiq.config import load_config, load_dotenv_if_present
from clauseiq.logging_setup import get_logger
from clauseiq.privacy import mask_in_name

log = get_logger("clauseiq.api")

DESCRIPTION = """
Audit-ready document intelligence for Indian BFSI onboarding and claims.

**All inference runs locally.** No document content leaves the host machine: the model is
served by Ollama on this machine, not by a hosted provider. That is what makes the DPDP
Act data-residency position architectural rather than contractual.

This API and the Streamlit console are two surfaces over the same
`clauseiq.service` layer, so they cannot drift apart in behaviour.

### Where to start

* `GET /health` - which dependencies are up. Check this first when something misbehaves.
* `POST /extract` - upload a PDF and get audit-ready structured fields back.
* `POST /qa` - ask a compliance question and get a cited answer, or an explicit refusal.

### Two behaviours worth knowing about

* **Extraction is slow and that is expected.** Local inference on a 4B model takes roughly
  40 to 180 seconds per document depending on how many fields it has. Set a generous
  client timeout.
* **Compliance answers can refuse.** When retrieval evidence falls below the configured
  threshold the API returns `insufficient: true` *without calling the model at all*. That
  is a feature: a confidently wrong answer about a regulatory obligation is the most
  expensive output this system could produce.
"""

TAGS = [
    {"name": "system", "description": "Health, configuration and schema introspection."},
    {"name": "extraction", "description": "Run the pipeline over a document."},
    {"name": "review", "description": "The human review queue and reviewer decisions."},
    {"name": "audit", "description": "The append-only, hash-chained audit log."},
    {"name": "compliance", "description": "Cited question answering over the regulation corpus."},
    {"name": "evaluation", "description": "Measured results from the last evaluation run."},
]


def create_app() -> FastAPI:
    load_dotenv_if_present()

    app = FastAPI(
        title="ClauseIQ API",
        description=DESCRIPTION,
        version=__version__,
        openapi_tags=TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # The console runs on another port, which a browser counts as another origin. These
    # headers let it read replies. `access.refusal` below is what keeps everyone else out.
    cfg = load_config()
    allowed_origins = list(cfg.get("api.allowed_origins"))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Above its own limit of 1 MB Starlette moves an upload into a temporary file. The original
    # of an identity document should not be written anywhere, so the limit is raised.
    MultiPartParser.spool_max_size = int(cfg.get("api.upload_memory_mb")) * 2**20

    @app.middleware("http")
    async def _refuse_uploads_unread(request: Request, call_next):
        """Turn an upload away on a read-only demo before its body has been received.

        The route refuses too, but by then the file has already been read in.
        """
        if request.method == "POST" and request.url.path == "/extract":
            try:
                demo.refuse_uploads_if_read_only()
            except demo.ReadOnlyError as exc:
                return await _read_only(request, exc)
        return await call_next(request)

    # Added last, so it runs first.
    @app.middleware("http")
    async def _only_the_local_console(request: Request, call_next):
        reason = access.refusal(
            request.method, request.headers, allowed_origins=allowed_origins,
            allowed_hosts=None if demo.is_enabled() else cfg.get("api.allowed_hosts"),
        )
        if reason:
            return JSONResponse(status_code=403, content={"detail": reason})
        return await call_next(request)

    @app.exception_handler(demo.ReadOnlyError)
    async def _read_only(request, exc: demo.ReadOnlyError):
        """A read-only refusal is a 403 with the reason, not an opaque 500.

        A caller hitting a disabled endpoint should learn why it is disabled and what to
        do instead, which is information the exception already carries.
        """
        return JSONResponse(
            status_code=403,
            content={"detail": str(exc), "demo": True, "read_only": True},
        )

    @app.get("/demo", tags=["system"], summary="Demo-mode status and provenance")
    def get_demo() -> dict[str, Any]:
        """Whether this instance is a replay demo, and what run it is replaying.

        Returns `enabled: false` on a normal instance. On a demo it carries the model,
        prompt version and commit behind every recorded result, so a caller never has to
        guess whether a response came from a live pipeline.
        """
        return service.demo_banner()

    @app.get(
        "/demo/questions", tags=["compliance"],
        summary="Questions this demo can answer",
    )
    def get_demo_questions() -> dict[str, Any]:
        """The recorded question set.

        Only meaningful on a demo instance, where retrieval cannot run live. A question
        outside this list gets an explicit not-in-demo response, which is deliberately
        distinct from the system's insufficient-evidence refusal.
        """
        return {
            "demo": demo.is_enabled(),
            "questions": demo.recorded_questions() if demo.is_enabled() else [],
        }

    # ---------------- system ----------------

    @app.get("/health", tags=["system"], summary="Dependency status")
    def get_health() -> dict[str, Any]:
        """Report each dependency separately.

        The useful question is not "is it up" but "which part is missing": the review and
        audit endpoints work with Ollama down, and the extraction and Q&A endpoints do not.
        """
        return service.health()

    @app.get("/config", tags=["system"], summary="Active configuration")
    def get_config() -> dict[str, Any]:
        return service.configuration()

    @app.get("/doc-types", tags=["system"], summary="Document types and their fields")
    def get_doc_types() -> list[dict[str, Any]]:
        """The field specification driving prompts, validators and evaluation alike."""
        return service.document_types()

    @app.get("/corpus", tags=["system"], summary="Bundled synthetic corpus")
    def get_corpus() -> list[dict[str, Any]]:
        """Every document in the synthetic corpus. All data is fabricated."""
        return service.corpus_documents()

    @app.get("/storage", tags=["system"], summary="Disk usage by data directory")
    def get_storage() -> dict[str, Any]:
        return service.disk_usage()

    # ---------------- extraction ----------------

    @app.post("/extract", tags=["extraction"], summary="Extract from an uploaded PDF")
    async def post_extract(
        file: UploadFile = File(description="The PDF to process."),
        doc_type: str | None = Form(
            default=None,
            description="Force a document type instead of classifying. Useful for "
                        "measuring extraction independently of classification.",
        ),
        reference_name: str | None = Form(
            default=None,
            description="Customer-master name to cross-check extracted names against.",
        ),
        actor: str = Form(default="api"),
        enqueue: bool = Form(default=True),
    ) -> dict[str, Any]:
        """Run ingest, classify, extract, validate, score and route over one PDF.

        Expect 40 to 180 seconds on local inference. Every field in the response carries
        its source page, a verbatim evidence span, the validator verdict and a blended
        confidence, and any Aadhaar number is masked during ingestion before the model
        ever sees it.

        The file itself is not kept. A copy rebuilt from the masked page images is, and
        `source_sha256` identifies the original.
        """
        if not file.filename:
            raise HTTPException(status_code=400, detail="a filename is required")
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="the uploaded file is empty")
        if not content.startswith(b"%PDF"):
            raise HTTPException(
                status_code=415,
                detail="this does not look like a PDF (no %PDF header)",
            )

        try:
            return service.extract_upload(
                file.filename, content, doc_type=doc_type, reference_name=reference_name,
                enqueue_result=enqueue, actor=actor,
            )
        except demo.ReadOnlyError:
            # Must propagate to the 403 handler: the broad except below would otherwise
            # turn a deliberate, explained refusal into an opaque 500.
            raise
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=f"unknown doc_type: {exc}") from exc
        except Exception as exc:
            log.exception("extraction failed for %s", mask_in_name(file.filename))
            raise HTTPException(
                status_code=500, detail=f"extraction failed: {type(exc).__name__}: {exc}"
            ) from exc

    @app.post(
        "/extract/corpus/{doc_id}", tags=["extraction"],
        summary="Extract a bundled corpus document by id",
    )
    def post_extract_corpus(doc_id: str, body: ExtractCorpusRequest | None = None) -> dict[str, Any]:
        """Extract one document from the synthetic corpus.

        Served from the committed response cache where available, so this usually returns
        in under a second rather than running the model.
        """
        body = body or ExtractCorpusRequest()
        try:
            return service.extract_corpus_document(
                doc_id, actor=body.actor, enqueue_result=body.enqueue
            )
        except demo.ReadOnlyError:
            raise
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            log.exception("extraction failed for %s", doc_id)
            raise HTTPException(
                status_code=500, detail=f"extraction failed: {type(exc).__name__}: {exc}"
            ) from exc

    # ---------------- review ----------------

    @app.get("/stats", tags=["review"], summary="Queue counts by status")
    def get_stats() -> dict[str, int]:
        return service.queue_stats()

    @app.get("/documents", tags=["review"], summary="List processed documents")
    def get_documents(
        status: str | None = Query(
            default=None,
            description="pending | approved | escalated | auto_approved",
        ),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """Lowest confidence first, so the queue surfaces the riskiest work."""
        return service.list_documents(status=status, limit=limit)

    @app.get("/documents/{doc_id}", tags=["review"], summary="One document's artifact")
    def get_document(doc_id: str) -> dict[str, Any]:
        item = service.get_document(doc_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no document {doc_id!r}")
        return item

    @app.get(
        "/documents/{doc_id}/pages/{page}", tags=["review"],
        summary="A rendered page image", response_class=FileResponse,
    )
    def get_page_image(doc_id: str, page: int) -> FileResponse:
        """The rasterized page, for showing the source beside the extracted fields."""
        path: Path | None = service.page_image(doc_id, page)
        if path is None:
            raise HTTPException(
                status_code=404,
                detail=f"no stored image for {doc_id!r} page {page}; "
                       "re-run extraction with image saving enabled",
            )
        return FileResponse(str(path), media_type="image/jpeg")

    @app.post("/documents/{doc_id}/override", tags=["review"], summary="Correct a field")
    def post_override(doc_id: str, body: OverrideRequest) -> dict[str, Any]:
        """Correct one extracted value.

        The original model output, the correction, the actor and the mandatory reason are
        all written to the append-only audit log.
        """
        try:
            return service.override(
                doc_id, body.field_name, body.new_value,
                actor=body.actor, reason=body.reason,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/documents/{doc_id}/approve", tags=["review"], summary="Approve a document")
    def post_approve(doc_id: str, body: ApproveRequest) -> dict[str, Any]:
        try:
            return service.approve(doc_id, actor=body.actor, reason=body.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/documents/{doc_id}/escalate", tags=["review"], summary="Escalate a document")
    def post_escalate(doc_id: str, body: EscalateRequest) -> dict[str, Any]:
        try:
            return service.escalate(doc_id, actor=body.actor, reason=body.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ---------------- audit ----------------

    @app.get("/audit", tags=["audit"], summary="Audit log entries, newest first")
    def get_audit(
        doc_id: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> list[dict[str, Any]]:
        return service.audit_entries(doc_id=doc_id, limit=limit)

    @app.get("/audit/verify", tags=["audit"], summary="Verify the hash chain")
    def get_audit_verify() -> dict[str, Any]:
        """Recompute the chain from its genesis hash.

        SQLite triggers already reject UPDATE and DELETE, so no code path can rewrite
        history. This catches an edit made by going *around* the triggers, which is the
        threat the triggers alone cannot address.
        """
        return service.verify_audit_chain()

    # ---------------- compliance ----------------

    @app.post("/qa", tags=["compliance"], summary="Ask a compliance question")
    def post_qa(body: QuestionRequest) -> dict[str, Any]:
        """Answer from the regulation corpus with inline citations, or refuse.

        When the top retrieval evidence score falls below `rag.min_evidence_score` the
        response has `insufficient: true` and `gated_before_model: true`, meaning the
        refusal was decided deterministically without a model call. Every citation in an
        answer is resolved against the chunks actually retrieved, and any that does not
        resolve is reported in `unresolved_citations` rather than presented as a source.
        """
        try:
            return service.ask(body.question, role=body.role, channel=body.channel)
        except demo.ReadOnlyError:
            raise
        except Exception as exc:
            log.exception("question answering failed")
            raise HTTPException(
                status_code=500, detail=f"{type(exc).__name__}: {exc}"
            ) from exc

    # ---------------- evaluation ----------------

    @app.get("/metrics", tags=["evaluation"], summary="Last evaluation run's metrics")
    def get_metrics() -> dict[str, Any]:
        data = service.metrics()
        if data is None:
            raise HTTPException(
                status_code=404,
                detail="no evaluation run found. Run `make extract && make eval` first.",
            )
        return data

    return app


app = create_app()
