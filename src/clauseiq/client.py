"""HTTP client for the ClauseIQ API.

Deliberately mirrors ``clauseiq.service`` method for method and shape for shape. That is
the whole point: the console asks for one or the other at startup and every page works
unchanged, because both return the same plain dicts.

Keeping the two in step is enforced by a test that compares their public method names, so
adding an operation to one and forgetting the other fails the suite rather than surfacing
as a missing attribute at runtime in whichever mode nobody tried.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from clauseiq.logging_setup import get_logger

log = get_logger("clauseiq.client")

DEFAULT_BASE_URL = "http://localhost:8000"
# Local inference on a 4B model takes 40 to 180 seconds for a dense document, so the
# default read timeout has to be generous or the console reports a failure for a request
# that was working fine.
DEFAULT_TIMEOUT = 900.0


class ApiError(RuntimeError):
    """An API call failed. Carries the status code and the server's detail message."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ApiClient:
    """Remote counterpart to ``clauseiq.service``."""

    def __init__(
        self, base_url: str | None = None, timeout: float | None = None
    ) -> None:
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout or DEFAULT_TIMEOUT
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(base_url=self.base_url, timeout=self.timeout)
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ------------------------------------------------------------------
    # transport
    # ------------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        import httpx

        try:
            response = self.client.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise ApiError(
                f"cannot reach the ClauseIQ API at {self.base_url}: {exc}. "
                "Start it with `make api`, or set api.mode to local in config.yaml to run "
                "the pipeline in-process."
            ) from exc

        if response.status_code >= 400:
            detail = response.text
            try:
                payload = response.json()
                detail = payload.get("detail", detail)
            except Exception:
                pass
            raise ApiError(
                f"{method} {path} failed with {response.status_code}: {detail}",
                status_code=response.status_code,
            )
        if not response.content:
            return None
        return response.json()

    def reachable(self) -> bool:
        """True when the API answers. Used by the console to report its mode honestly."""
        try:
            self._request("GET", "/health")
            return True
        except ApiError:
            return False

    # ------------------------------------------------------------------
    # operations, mirroring clauseiq.service
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def configuration(self) -> dict[str, Any]:
        return self._request("GET", "/config")

    def demo_banner(self) -> dict[str, Any]:
        return self._request("GET", "/demo")

    def document_types(self) -> list[dict[str, Any]]:
        return self._request("GET", "/doc-types")

    def corpus_documents(self) -> list[dict[str, Any]]:
        return self._request("GET", "/corpus")

    def disk_usage(self) -> dict[str, Any]:
        return self._request("GET", "/storage")

    def extract(
        self,
        pdf_path: str | Path,
        *,
        doc_id: str | None = None,
        doc_type: str | None = None,
        reference_name: str | None = None,
        enqueue_result: bool = True,
        actor: str = "console",
    ) -> dict[str, Any]:
        """Upload the PDF and extract it server side.

        ``doc_id`` is accepted for signature parity with the local service but is not
        sent: the server makes a new id from the uploaded filename, because it is the
        server that owns where the file lands.
        """
        path = Path(pdf_path)
        return self.extract_upload(
            path.name, path.read_bytes(), doc_type=doc_type, reference_name=reference_name,
            enqueue_result=enqueue_result, actor=actor,
        )

    def extract_upload(
        self,
        filename: str,
        content: bytes,
        *,
        doc_type: str | None = None,
        reference_name: str | None = None,
        enqueue_result: bool = True,
        actor: str = "console",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"actor": actor, "enqueue": str(enqueue_result).lower()}
        if doc_type:
            data["doc_type"] = doc_type
        if reference_name:
            data["reference_name"] = reference_name
        return self._request(
            "POST", "/extract",
            files={"file": (filename, content, "application/pdf")},
            data=data,
        )

    def extract_corpus_document(
        self, doc_id: str, *, actor: str = "console", enqueue_result: bool = True
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/extract/corpus/{doc_id}",
            json={"actor": actor, "enqueue": enqueue_result},
        )

    def queue_stats(self) -> dict[str, int]:
        return self._request("GET", "/stats")

    def list_documents(
        self, status: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        return self._request("GET", "/documents", params=params)

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        try:
            return self._request("GET", f"/documents/{doc_id}")
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise

    def override(
        self, doc_id: str, field_name: str, new_value: str | None, *,
        actor: str, reason: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/documents/{doc_id}/override",
            json={"field_name": field_name, "new_value": new_value,
                  "actor": actor, "reason": reason},
        )

    def approve(
        self, doc_id: str, *, actor: str, reason: str | None = None
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/documents/{doc_id}/approve",
            json={"actor": actor, "reason": reason},
        )

    def escalate(self, doc_id: str, *, actor: str, reason: str) -> dict[str, Any]:
        return self._request(
            "POST", f"/documents/{doc_id}/escalate",
            json={"actor": actor, "reason": reason},
        )

    def audit_entries(
        self, doc_id: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if doc_id:
            params["doc_id"] = doc_id
        return self._request("GET", "/audit", params=params)

    def verify_audit_chain(self) -> dict[str, Any]:
        return self._request("GET", "/audit/verify")

    def ask(
        self, question: str, *, role: str = "analyst", channel: str = "console"
    ) -> dict[str, Any]:
        return self._request(
            "POST", "/qa",
            json={"question": question, "role": role,
                  # The API's channel field is a closed set; anything else is reported
                  # as "api" rather than rejected mid-conversation.
                  "channel": channel if channel in ("console", "api", "voice") else "api"},
        )

    def metrics(self) -> dict[str, Any] | None:
        try:
            return self._request("GET", "/metrics")
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise

    def page_image(self, doc_id: str, page: int) -> Path | None:
        """Fetch a page image, cache it locally, and return the local path.

        Signature parity with the local service matters here: the console renders page
        images from a filesystem path, so the remote mode writes the bytes to a temporary
        file rather than forcing every page to handle two kinds of image source. This
        route returns JPEG bytes rather than JSON, so it bypasses ``_request``.
        """
        import tempfile

        import httpx

        try:
            response = self.client.get(f"/documents/{doc_id}/pages/{page}")
        except httpx.RequestError as exc:
            log.debug("page image fetch failed for %s page %s: %s", doc_id, page, exc)
            return None
        if response.status_code != 200:
            return None

        cache_dir = Path(tempfile.gettempdir()) / "clauseiq_pages" / doc_id
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f"page_{int(page):03d}.jpg"
        target.write_bytes(response.content)
        return target
