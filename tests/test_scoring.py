"""Confidence blending and routing."""

from __future__ import annotations

import pytest

from clauseiq.config import load_config
from clauseiq.schemas import ExtractedDocument, ExtractedField
from clauseiq.scoring import score_document, score_field

WEIGHTS = {"llm_confidence": 0.45, "validator": 0.40, "ocr_quality": 0.15}
VALIDATOR = {"pass": 1.0, "not_applicable": 0.75, "fail": 0.0}


def field(**kw) -> ExtractedField:
    base = dict(name="f", value="v", llm_confidence=1.0, ocr_quality=1.0,
                validation_status="pass", required=True)
    base.update(kw)
    return ExtractedField(**base)


class TestConfigInvariants:
    def test_weights_sum_to_one(self):
        """An unnormalised blend makes every confidence number meaningless."""
        weights = load_config().get("scoring.weights")
        assert sum(float(v) for v in weights.values()) == pytest.approx(1.0)

    def test_threshold_in_range(self):
        assert 0.0 <= float(load_config().get("scoring.review_threshold")) <= 1.0


class TestFieldScoring:
    def test_everything_perfect_scores_one(self):
        f = field()
        assert score_field(f, weights=WEIGHTS, validator_scores=VALIDATOR) == pytest.approx(1.0)

    def test_validator_failure_drags_the_score_down(self):
        f = field(validation_status="fail")
        # Loses the whole validator weight even with perfect model confidence.
        assert score_field(f, weights=WEIGHTS, validator_scores=VALIDATOR) == pytest.approx(0.60)

    def test_not_applicable_sits_between_pass_and_fail(self):
        """"No rule covers this" must not be scored as "verified correct"."""
        passed = score_field(field(), weights=WEIGHTS, validator_scores=VALIDATOR)
        na = score_field(field(validation_status="not_applicable"),
                         weights=WEIGHTS, validator_scores=VALIDATOR)
        failed = score_field(field(validation_status="fail"),
                             weights=WEIGHTS, validator_scores=VALIDATOR)
        assert failed < na < passed

    def test_poor_ocr_reduces_the_score(self):
        good = score_field(field(ocr_quality=1.0), weights=WEIGHTS, validator_scores=VALIDATOR)
        poor = score_field(field(ocr_quality=0.3), weights=WEIGHTS, validator_scores=VALIDATOR)
        assert poor < good

    def test_scores_are_clamped(self):
        f = field(llm_confidence=5.0, ocr_quality=-2.0)
        score = score_field(f, weights=WEIGHTS, validator_scores=VALIDATOR)
        assert 0.0 <= score <= 1.0


class TestDocumentRouting:
    def _doc(self, **kw) -> ExtractedDocument:
        base = dict(doc_id="d", source_path="p", doc_type="kyc_pan")
        base.update(kw)
        return ExtractedDocument(**base)

    def test_clean_document_is_auto_approved(self):
        doc = self._doc(fields=[field(name="a"), field(name="b")])
        score_document(doc)
        assert not doc.requires_review
        assert doc.document_confidence > 0.9

    def test_validator_failure_forces_review(self):
        doc = self._doc(fields=[field(name="a"), field(name="b", validation_status="fail",
                                                        validation_message="bad PAN")])
        score_document(doc)
        assert doc.requires_review
        assert any("bad PAN" in r for r in doc.review_reasons)

    def test_empty_extraction_never_auto_approves(self):
        """A document with nothing extracted must not pass for lack of disagreement."""
        doc = self._doc(fields=[])
        score_document(doc)
        assert doc.requires_review
        assert any("no fields" in r for r in doc.review_reasons)

    def test_unknown_type_forces_review(self):
        doc = self._doc(doc_type="unknown", fields=[field()])
        score_document(doc)
        assert doc.requires_review

    def test_ingestion_error_forces_review(self):
        doc = self._doc(fields=[field()], errors=["OCR failed on page 1"])
        score_document(doc)
        assert doc.requires_review

    def test_failed_aadhaar_checksum_forces_review(self):
        doc = self._doc(fields=[field()], aadhaar_checksum_valid=False)
        score_document(doc)
        assert doc.requires_review
        assert any("Verhoeff" in r for r in doc.review_reasons)

    def test_valid_checksum_does_not_force_review(self):
        doc = self._doc(fields=[field()], aadhaar_checksum_valid=True)
        score_document(doc)
        assert not doc.requires_review

    def test_required_fields_weigh_more(self):
        """A missing optional nominee should not sink a document the way a policy number does."""
        optional_bad = self._doc(fields=[
            field(name="a", required=True),
            field(name="b", required=False, validation_status="not_applicable"),
        ])
        required_bad = self._doc(fields=[
            field(name="a", required=True),
            field(name="b", required=True, validation_status="not_applicable"),
        ])
        score_document(optional_bad)
        score_document(required_bad)
        assert optional_bad.document_confidence > required_bad.document_confidence


class TestBackendValidation:
    """Every registered backend must pass config validation.

    These drifted apart once already: the backend was renamed from `mock` to `heuristic`
    but the validator's allowlist was not updated, so setting the new name raised a
    ConfigError. It surfaced only when the demo deployment set it through an environment
    variable, which no test covered.
    """

    def test_every_registered_backend_is_valid_config(self):
        import yaml

        from clauseiq.config import _validate
        from clauseiq.extract.backends import BACKENDS

        base = yaml.safe_load(
            (__import__("pathlib").Path("config.yaml")).read_text()
        )
        for backend in (*BACKENDS, "mock"):
            data = {**base, "llm": {**base["llm"], "backend": backend}}
            _validate(data)   # must not raise

    def test_an_unknown_backend_is_rejected(self):
        import pytest as _pytest
        import yaml

        from clauseiq.config import ConfigError, _validate

        base = yaml.safe_load(
            (__import__("pathlib").Path("config.yaml")).read_text()
        )
        data = {**base, "llm": {**base["llm"], "backend": "gpt-whatever"}}
        with _pytest.raises(ConfigError, match="llm.backend"):
            _validate(data)
