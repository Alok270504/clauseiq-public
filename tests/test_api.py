"""API tests.

Exercised with FastAPI's TestClient, so no server needs to be running. The extraction and
Q&A routes are covered for their contract (validation, error codes, refusal shape) rather
than by running the model on every test run, which would make the suite take an hour.
"""

from __future__ import annotations

import inspect

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from clauseiq import service  # noqa: E402
from clauseiq.api.app import create_app  # noqa: E402
from clauseiq.client import ApiClient  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), base_url="http://localhost:8000")


class TestSystemRoutes:
    def test_health_reports_each_dependency_separately(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        # "Is it up" is the less useful question than "which part is missing".
        for dependency in ("ollama", "ocr", "database", "rag_index", "corpus"):
            assert dependency in body["checks"]

    def test_config_exposes_the_thresholds(self, client):
        body = client.get("/config").json()
        assert 0.0 <= body["review_threshold"] <= 1.0
        assert 0.0 <= body["min_evidence_score"] <= 1.0
        assert sum(body["scoring_weights"].values()) == pytest.approx(1.0)

    def test_doc_types_match_the_schema_module(self, client):
        from clauseiq.schemas import DOC_TYPES

        body = client.get("/doc-types").json()
        assert {t["key"] for t in body} == set(DOC_TYPES)
        for t in body:
            assert t["fields"], f"{t['key']} has no fields"

    def test_corpus_lists_documents(self, client):
        body = client.get("/corpus").json()
        if body:
            assert {"doc_id", "filename"} <= set(body[0])

    def test_openapi_schema_is_generated(self, client):
        body = client.get("/openapi.json").json()
        assert body["info"]["title"] == "ClauseIQ API"
        for path in ("/health", "/extract", "/qa", "/audit/verify"):
            assert path in body["paths"]

    def test_docs_are_served(self, client):
        assert client.get("/docs").status_code == 200


class TestReviewRoutes:
    def test_stats_returns_counts(self, client):
        body = client.get("/stats").json()
        assert "total" in body

    def test_documents_list_accepts_a_status_filter(self, client):
        assert client.get("/documents", params={"status": "pending"}).status_code == 200

    def test_limit_is_validated(self, client):
        assert client.get("/documents", params={"limit": 0}).status_code == 422
        assert client.get("/documents", params={"limit": 99999}).status_code == 422

    def test_unknown_document_is_404(self, client):
        r = client.get("/documents/definitely-not-a-document")
        assert r.status_code == 404
        assert "definitely-not-a-document" in r.json()["detail"]

    def test_override_without_a_reason_is_rejected(self, client):
        """A reason is mandatory, and the API must enforce it, not just the console."""
        r = client.post(
            "/documents/whatever/override",
            json={"field_name": "pan_number", "new_value": "X", "actor": "t",
                  "reason": ""},
        )
        assert r.status_code == 422

    def test_override_without_an_actor_is_rejected(self, client):
        r = client.post(
            "/documents/whatever/override",
            json={"field_name": "pan_number", "new_value": "X", "reason": "fix"},
        )
        assert r.status_code == 422

    def test_escalate_without_a_reason_is_rejected(self, client):
        r = client.post("/documents/whatever/escalate",
                        json={"actor": "t", "reason": ""})
        assert r.status_code == 422

    def test_override_on_a_missing_document_is_404(self, client):
        r = client.post(
            "/documents/no-such-doc/override",
            json={"field_name": "pan_number", "new_value": "X", "actor": "t",
                  "reason": "fix"},
        )
        assert r.status_code == 404

    def test_missing_page_image_is_404_with_a_hint(self, client):
        r = client.get("/documents/no-such-doc/pages/1")
        assert r.status_code == 404
        assert "image" in r.json()["detail"].lower()


class TestNoNumberComesBack:
    """What a caller sends must not come back, or stay behind, as a full Aadhaar number."""

    NUMBER = "1234 5678 9010"           # starts with 1, so it cannot be a real one

    @staticmethod
    def _pdf() -> bytes:
        import pymupdf

        doc = pymupdf.open()
        page = doc.new_page()
        for i, line in enumerate(("INCOME TAX DEPARTMENT", "Permanent Account Number",
                                  "Name : Advik Maharaj", "Date of Birth : 02/02/1983",
                                  "ABCPM1234F")):
            page.insert_text((72, 100 + 30 * i), line, fontsize=12)
        return doc.tobytes()

    @pytest.fixture
    def uploaded(self, client, isolated_data) -> dict:
        r = client.post("/extract", files={
            "file": (f"scan_{self.NUMBER}.pdf", self._pdf(), "application/pdf")})
        assert r.status_code == 200, r.text
        assert "5678" not in r.text
        return r.json()

    def test_a_number_in_the_filename_is_not_stored(self, client, uploaded, isolated_data):
        assert uploaded["doc_id"].startswith("scan_XXXXXXXX9010")
        assert "5678" not in client.get("/documents").text + client.get("/audit").text
        assert not [p for p in isolated_data.rglob("*") if "5678" in p.name]

    def test_approving_with_a_number_in_the_reason(self, client, uploaded):
        doc_id = uploaded["doc_id"]
        r = client.post(f"/documents/{doc_id}/approve",
                        json={"actor": "asha", "reason": f"matches {self.NUMBER}"})
        assert r.status_code == 200
        [entry] = [e for e in client.get("/audit").json() if e["action"] == "approved"]
        assert entry["doc_id"] == doc_id
        assert entry["reason"] == "matches XXXX XXXX 9010"
        assert client.get("/audit/verify").json()["verified"] is True

    def test_a_refused_correction_does_not_echo_the_number(self, client, uploaded):
        r = client.post(f"/documents/{uploaded['doc_id']}/override", json={
            "field_name": "full_name", "new_value": self.NUMBER, "actor": "a", "reason": "b"})
        assert r.status_code == 422
        assert "5678" not in r.text


class TestAuditRoutes:
    def test_audit_entries_are_returned(self, client):
        r = client.get("/audit", params={"limit": 5})
        assert r.status_code == 200
        entries = r.json()
        if entries:
            assert {"id", "ts", "actor", "action", "row_hash", "prev_hash"} <= set(entries[0])

    def test_chain_verification_passes(self, client):
        body = client.get("/audit/verify").json()
        assert body["verified"] is True, body["message"]


class TestExtractionRoutes:
    def test_non_pdf_upload_is_rejected(self, client):
        r = client.post(
            "/extract",
            files={"file": ("notes.txt", b"this is not a pdf", "text/plain")},
        )
        assert r.status_code == 415
        assert "PDF" in r.json()["detail"]

    def test_empty_upload_is_rejected(self, client):
        r = client.post("/extract", files={"file": ("empty.pdf", b"", "application/pdf")})
        assert r.status_code == 400

    def test_unknown_corpus_document_is_404(self, client):
        r = client.post("/extract/corpus/no-such-document")
        assert r.status_code == 404


class TestEvaluationRoute:
    def test_metrics_are_served_or_absent_with_guidance(self, client):
        r = client.get("/metrics")
        assert r.status_code in (200, 404)
        if r.status_code == 404:
            assert "make eval" in r.json()["detail"]
        else:
            assert "extraction" in r.json()


class TestWhoMayCall:
    """Other machines cannot connect, and other websites are turned away."""

    CONSOLE = "http://localhost:8501"

    def test_every_way_of_starting_it_listens_on_this_machine_only(self):
        import re
        from pathlib import Path

        import yaml

        repo = Path(__file__).resolve().parents[1]
        config = yaml.safe_load((repo / "config.yaml").read_text())
        assert config["api"]["host"] == "127.0.0.1"
        assert 'address = "127.0.0.1"' in (repo / ".streamlit/config.toml").read_text()
        for name in ("Makefile", "RUNNING.md"):
            assert "0.0.0.0" not in (repo / name).read_text(), name
        compose = yaml.safe_load((repo / "docker-compose.yml").read_text())
        for service_name, spec in compose["services"].items():
            assert all(p.startswith("127.0.0.1:") for p in spec["ports"]), service_name
        for command in re.findall(r"docker run.*", (repo / "Makefile").read_text()):
            assert "-p 127.0.0.1:" in command

    def test_the_console_and_ordinary_programs_are_accepted(self, client):
        assert client.get("/config").status_code == 200
        r = client.get("/config", headers={"origin": self.CONSOLE})
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == self.CONSOLE

    @pytest.mark.parametrize("headers", [
        {"origin": "https://example.com"},
        {"origin": "http://localhost:3000"},                    # another local program
        {"origin": "null"},                                     # a sandboxed frame or a file
        {"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors", "sec-fetch-dest": "image"},
        {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate", "sec-fetch-dest": "iframe"},
        # A domain pointed at 127.0.0.1. The browser sees one origin and adds nothing else.
        {"host": "evil.example:8000"},
        {"host": "evil.example:8000", "origin": "http://evil.example:8000"},
    ])
    def test_a_website_can_read_nothing(self, client, headers):
        r = client.get("/documents", headers=headers)
        assert r.status_code == 403
        assert "access-control-allow-origin" not in r.headers

    def test_a_website_cannot_upload_or_approve(self, client, isolated_data, monkeypatch):
        """A form post reaches a server whatever its CORS headers say."""
        monkeypatch.setattr(service, "extract_upload", lambda *a, **k: 1 / 0)
        origin = {"origin": "https://example.com"}
        r = client.post("/extract", headers=origin,
                        files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")})
        assert r.status_code == 403
        r = client.post("/documents/d/approve", json={"actor": "a"}, headers=origin)
        assert r.status_code == 403
        preflight = client.options("/documents/d/approve", headers={
            **origin, "access-control-request-method": "POST"})
        assert preflight.status_code == 403

    def test_following_a_link_and_using_the_docs_page_still_work(self, client):
        opened = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                  "sec-fetch-dest": "document"}
        assert client.get("/docs", headers=opened).status_code == 200
        r = client.get("/config", headers={"origin": "http://localhost:8000",
                                           "sec-fetch-site": "same-origin"})
        assert r.status_code == 200

    def test_the_hosted_demo_answers_at_its_own_address(self, monkeypatch):
        from clauseiq.config import load_config

        monkeypatch.setitem(load_config().data["demo"], "enabled", True)
        demo_client = TestClient(create_app(), base_url="https://clauseiq-api.example")
        assert demo_client.get("/demo").status_code == 200
        same = {"origin": "https://clauseiq-api.example"}
        assert demo_client.get("/config", headers=same).status_code == 200
        other = {"origin": "https://example.com"}
        assert demo_client.get("/config", headers=other).status_code == 403


class TestServiceClientParity:
    """The console swaps one for the other, so their surfaces must not drift.

    Adding an operation to the service and forgetting the client would otherwise surface
    as an AttributeError at runtime, in whichever mode nobody happened to test.
    """

    # Legitimately one-sided: connection state is a transport concern with no local
    # equivalent.
    SERVICE_ONLY: set[str] = set()
    CLIENT_ONLY = {"close", "reachable"}

    def _service_ops(self) -> set[str]:
        return {
            name for name, obj in inspect.getmembers(service, inspect.isfunction)
            if not name.startswith("_") and obj.__module__ == "clauseiq.service"
        }

    def _client_ops(self) -> set[str]:
        return {
            name for name, _ in inspect.getmembers(ApiClient, inspect.isfunction)
            if not name.startswith("_")
        }

    def test_client_implements_every_service_operation(self):
        missing = self._service_ops() - self._client_ops() - self.SERVICE_ONLY
        assert not missing, f"ApiClient is missing: {sorted(missing)}"

    def test_client_adds_nothing_unexpected(self):
        extra = self._client_ops() - self._service_ops() - self.CLIENT_ONLY
        assert not extra, f"ApiClient has operations the service lacks: {sorted(extra)}"

    def test_unreachable_api_raises_a_useful_error(self):
        from clauseiq.client import ApiError

        client = ApiClient(base_url="http://127.0.0.1:9", timeout=2.0)
        assert client.reachable() is False
        with pytest.raises(ApiError, match="cannot reach"):
            client.queue_stats()


class TestDemoMode:
    """Public demo mode: replay recorded results, refuse writes, stay out of torch.

    These are the properties a public URL depends on, so they are asserted rather than
    assumed. The read-only refusals in particular close two real holes: a stranger
    uploading a genuine identity document to a server the author operates, and anyone
    writing into an append-only audit log that cannot be cleaned up.
    """

    @pytest.fixture
    def demo_client(self, monkeypatch) -> TestClient:
        from clauseiq import demo
        from clauseiq.config import load_config

        monkeypatch.setenv("CLAUSEIQ_DEMO", "1")
        monkeypatch.setenv("CLAUSEIQ_DEMO_READ_ONLY", "1")
        load_config.cache_clear()
        demo.manifest.cache_clear()
        demo.qa_pack.cache_clear()
        yield TestClient(create_app(), base_url="http://localhost:8000")
        load_config.cache_clear()
        demo.manifest.cache_clear()
        demo.qa_pack.cache_clear()

    def test_demo_route_reports_provenance(self, demo_client):
        body = demo_client.get("/demo").json()
        assert body["enabled"] is True and body["read_only"] is True
        # A visitor must never have to guess which run they are looking at.
        assert body["provenance"].get("model")
        assert body["provenance"].get("git_sha")

    def test_recorded_questions_are_listed(self, demo_client):
        body = demo_client.get("/demo/questions").json()
        assert body["demo"] is True
        assert len(body["questions"]) >= 10

    def test_a_recorded_question_replays_with_citations(self, demo_client):
        question = demo_client.get("/demo/questions").json()["questions"][0]
        body = demo_client.post("/qa", json={"question": question}).json()
        assert body.get("replayed") is True
        assert "evidence" in body

    def test_question_matching_ignores_case_and_punctuation(self, demo_client):
        question = demo_client.get("/demo/questions").json()["questions"][0]
        mangled = f"  {question.upper().replace('?', '')}  "
        body = demo_client.post("/qa", json={"question": mangled}).json()
        assert body.get("replayed") is True, "normalised matching failed"

    def test_unknown_question_is_not_in_demo_not_insufficient_evidence(self, demo_client):
        """These two mean different things and must not be conflated.

        Insufficient evidence is a real finding about the corpus and a feature of the
        retrieval gate. Not-in-demo is a limitation of the hosting. Dressing the second
        up as the first would misrepresent the system.
        """
        body = demo_client.post(
            "/qa", json={"question": "who won the 2011 cricket world cup"}
        ).json()
        assert body.get("not_in_demo") is True
        assert "NOT_IN_DEMO" in body["answer"]
        assert body.get("gated_before_model") is False

    def test_upload_is_forbidden_with_an_explanation(self, demo_client):
        r = demo_client.post(
            "/extract",
            files={"file": ("x.pdf", b"%PDF-1.4 stub", "application/pdf")},
        )
        assert r.status_code == 403
        body = r.json()
        assert body["read_only"] is True
        assert "upload" in body["detail"].lower()

    @pytest.mark.parametrize("endpoint,payload", [
        ("approve", {"actor": "stranger"}),
        ("escalate", {"actor": "stranger", "reason": "x"}),
        ("override", {"field_name": "full_name", "new_value": "X",
                      "actor": "stranger", "reason": "y"}),
    ])
    def test_reviewer_actions_are_forbidden(self, demo_client, endpoint, payload):
        r = demo_client.post(f"/documents/kyc_pan_001/{endpoint}", json=payload)
        assert r.status_code == 403
        assert r.json()["read_only"] is True

    def test_corpus_extraction_replays_the_recorded_artifact(self, demo_client):
        from clauseiq import demo

        available = demo.list_extractions()
        if not available:
            pytest.skip("no demo pack built")
        r = demo_client.post(f"/extract/corpus/{available[0]}")
        assert r.status_code == 200
        body = r.json()
        assert body.get("replayed") is True
        assert body["fields"]

    def test_demo_is_off_by_default(self, client):
        assert client.get("/demo").json()["enabled"] is False


class TestDemoImportFootprint:
    def test_demo_module_graph_avoids_the_heavy_stack(self):
        """The demo must not import torch, ChromaDB or the OCR stack.

        That is what takes the footprint from ~539 MB to ~152 MB and makes a free 512 MB
        instance viable. Every ML import in this codebase sits inside the function that
        uses it; this test fails if one migrates to module level, which would break the
        deployment in a way that only shows up as an out-of-memory kill in production.
        """
        import subprocess
        import sys
        from pathlib import Path

        repo = Path(__file__).resolve().parents[1]
        probe = (
            "import sys;"
            "sys.path.insert(0, 'src');"
            "import clauseiq.demo, clauseiq.service, clauseiq.api.app;"
            "heavy = [m for m in ('torch','sentence_transformers','chromadb','cv2',"
            "'rapidocr_onnxruntime','pymupdf','pdfplumber','ollama') if m in sys.modules];"
            "print(','.join(heavy))"
        )
        out = subprocess.run(
            [sys.executable, "-c", probe], cwd=repo,
            capture_output=True, text=True, timeout=180,
        )
        assert out.returncode == 0, out.stderr[-600:]
        imported = [m for m in out.stdout.strip().split(",") if m]
        assert not imported, f"demo import graph pulls in: {imported}"

    def test_demo_requirements_exclude_the_heavy_stack(self):
        from pathlib import Path

        # Dependency lines only. The file's header explains *why* torch and the others
        # are excluded, and an earlier version of this test matched that prose and
        # failed on its own documentation.
        text = (Path(__file__).resolve().parents[1] / "requirements-demo.txt").read_text()
        requirements = [
            line.split("#")[0].strip().lower()
            for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        for package in ("torch", "sentence-transformers", "chromadb", "opencv-python",
                        "rapidocr", "pymupdf", "pdfplumber", "pytesseract"):
            offending = [r for r in requirements if r.startswith(package)]
            assert not offending, f"{package} is a demo dependency: {offending}"

        # And the ones it must keep.
        for package in ("streamlit", "fastapi", "pydantic"):
            assert any(r.startswith(package) for r in requirements), \
                f"{package} is missing from requirements-demo.txt"


class TestReportGeneration:
    """The PDF report must be built from measured results.

    A report that gets emailed is exactly where a stale hand-copied number would do the
    most damage, because the reader cannot check it against a run.
    """

    def test_report_builds_and_carries_the_measured_numbers(self, tmp_path):
        import json
        import subprocess
        import sys
        from pathlib import Path

        repo = Path(__file__).resolve().parents[1]
        metrics_path = repo / "data/out/metrics.json"
        if not metrics_path.exists():
            pytest.skip("no metrics; run `make eval` first")
        pytest.importorskip("reportlab")
        pymupdf = pytest.importorskip("pymupdf")

        out = tmp_path / "report.pdf"
        result = subprocess.run(
            [sys.executable, "scripts/build_report.py", "--out", str(out),
             "--author", "Test"],
            cwd=repo, capture_output=True, text=True, timeout=300,
        )
        assert result.returncode == 0, result.stderr[-800:]
        assert out.exists() and out.stat().st_size > 10_000

        doc = pymupdf.open(str(out))
        try:
            raw = "".join(page.get_text() for page in doc)
            assert doc.page_count >= 5
        finally:
            doc.close()
        # Collapse whitespace: a phrase wrapped across two lines is a typesetting
        # detail, not missing content, and asserting on the raw extraction would make
        # this test fail whenever the layout reflows.
        text = " ".join(raw.split())

        m = json.loads(metrics_path.read_text())
        # Headline figures must appear exactly as the metrics file has them.
        expected = {
            "F1": f"{m['extraction']['overall']['f1'] * 100:.1f}%",
            "defect detection": f"{m['defects']['detection_rate'] * 100:.1f}%",
            "routing recall": f"{m['routing']['as_defect_detector']['recall'] * 100:.1f}%",
            "auto-approved": f"{m['routing']['pct_auto_approved'] * 100:.1f}%",
            "commit": m["run"]["git_sha"],
            "model": m["run"]["model"],
        }
        for label, value in expected.items():
            assert value in text, f"report is missing the measured {label}: {value}"

        # The honesty labels must survive into the PDF.
        for marker in ("ESTIMATE", "derived estimate", "proxy", "upper bound",
                       "45% caught", "time saving ignores the cost"):
            assert marker in text, f"report lost the {marker!r} qualifier"

    def test_report_refuses_to_build_without_metrics(self, tmp_path):
        """No measured results means no report, rather than a report with gaps."""
        import subprocess
        import sys
        from pathlib import Path

        repo = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "scripts/build_report.py",
             "--metrics", str(tmp_path / "absent.json"),
             "--out", str(tmp_path / "x.pdf")],
            cwd=repo, capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 1
        assert "measured results" in result.stdout
        assert not (tmp_path / "x.pdf").exists()
