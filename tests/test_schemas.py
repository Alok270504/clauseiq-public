"""Schema integrity. These invariants are what keep the pipeline's stages in step."""

from __future__ import annotations

import json

import pytest

from clauseiq.schemas import (
    DOC_TYPES, ExtractedDocument, ExtractedField, extraction_json_schema,
    extraction_model, spec,
)


class TestDocTypes:
    def test_all_types_have_fields_and_keywords(self):
        for key, s in DOC_TYPES.items():
            assert s.fields, f"{key} has no fields"
            assert s.keywords, f"{key} has no classifier keywords"
            assert s.label

    def test_field_names_unique_within_a_type(self):
        for key, s in DOC_TYPES.items():
            names = [f.name for f in s.fields]
            assert len(names) == len(set(names)), f"{key} has duplicate field names"

    def test_every_type_has_at_least_one_required_field(self):
        for key, s in DOC_TYPES.items():
            assert s.required_names, f"{key} has no required fields"

    def test_unknown_type_raises(self):
        with pytest.raises(KeyError):
            spec("not_a_real_type")


class TestJsonSchema:
    """Ollama compiles this schema into a decoding grammar, so its shape is load-bearing."""

    @pytest.mark.parametrize("doc_type", sorted(DOC_TYPES))
    def test_no_refs_or_defs_survive_inlining(self, doc_type):
        # A server that does not follow $ref would silently degrade to free-form text.
        text = json.dumps(extraction_json_schema(doc_type))
        assert "$ref" not in text
        assert "$defs" not in text

    @pytest.mark.parametrize("doc_type", sorted(DOC_TYPES))
    def test_every_field_key_is_required(self, doc_type):
        schema = extraction_json_schema(doc_type)
        assert set(schema["required"]) == set(spec(doc_type).field_names)

    @pytest.mark.parametrize("doc_type", sorted(DOC_TYPES))
    def test_value_is_required_but_nullable(self, doc_type):
        """The regression this guards is subtle and cost real debugging time.

        When ``value`` carried a default it became optional in the schema, and a 4B model
        emitted a correct ``source_span`` while omitting ``value`` entirely. Downstream
        that read as "field absent" on a document where the value was plainly present.
        """
        schema = extraction_json_schema(doc_type)
        for name in spec(doc_type).field_names:
            field_schema = schema["properties"][name]
            assert set(field_schema["required"]) == {
                "value", "source_page", "source_span", "confidence"
            }, f"{doc_type}.{name} does not require every key"
            # Required, but still allowed to be null for a genuinely absent value.
            types = json.dumps(field_schema["properties"]["value"])
            assert "null" in types

    @pytest.mark.parametrize("doc_type", sorted(DOC_TYPES))
    def test_no_defaults_anywhere(self, doc_type):
        # A default is what made a key optional in the first place.
        assert "default" not in json.dumps(extraction_json_schema(doc_type))

    def test_model_is_cached(self):
        assert extraction_model("kyc_pan") is extraction_model("kyc_pan")


class TestExtractedDocument:
    def test_round_trips_through_json(self):
        doc = ExtractedDocument(
            doc_id="d1", source_path="x.pdf", doc_type="kyc_pan",
            fields=[ExtractedField(name="pan_number", value="ABCPE1234F", kind="pan")],
        )
        payload = doc.as_dict()
        assert json.loads(json.dumps(payload))["fields"][0]["value"] == "ABCPE1234F"

    def test_field_lookup(self):
        doc = ExtractedDocument(
            doc_id="d", source_path="p", doc_type="kyc_pan",
            fields=[ExtractedField(name="full_name", value="A B")],
        )
        assert doc.field("full_name").value == "A B"
        assert doc.field("missing") is None
