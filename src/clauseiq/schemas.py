"""Document schemas: the single source of truth for the whole pipeline.

One field specification drives everything downstream, so the prompt, the ground-truth
labels, the validators, the confidence blend, and the evaluation matcher can never
drift apart:

* the JSON schema handed to the model for constrained decoding
* which fields are required (and therefore weighted higher in the document score)
* which rule validator applies to each field
* how the evaluator compares a predicted value to a labelled one (``kind``)

Adding a field means editing ``DOC_TYPES`` and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model

ValidationStatus = Literal["pass", "fail", "not_applicable"]

# Field kinds drive validator selection and evaluation-time comparison.
FieldKind = Literal[
    "text", "name", "address", "date", "amount", "rate", "int",
    "pan", "ifsc", "aadhaar", "passport", "account",
]


@dataclass(frozen=True)
class FieldSpec:
    """One extractable field."""

    name: str
    description: str
    kind: FieldKind = "text"
    required: bool = True


@dataclass(frozen=True)
class DocTypeSpec:
    """One document type: its fields plus the keywords the rule classifier uses."""

    key: str
    label: str
    fields: tuple[FieldSpec, ...]
    keywords: tuple[str, ...] = ()
    regulation: str = ""

    @property
    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)

    def spec_for(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def required_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.required)


class FieldExtraction(BaseModel):
    """What the model returns for a single field.

    ``value`` is None when the field is genuinely absent from the document. That is a
    correct answer for a defective document, not a failure, so the model is told to
    prefer null over a guess.

    **Every key here is required, deliberately, and none carries a default.** Ollama
    compiles this schema into a decoding grammar, and a JSON-Schema property that is not
    in ``required`` may legitimately be omitted. Giving ``value`` a default made it
    optional, and a 4B model then emitted a correct ``source_span`` of
    ``"Name : Advik Maharaj"`` while skipping ``value`` altogether, which read downstream
    as "field absent" on a document where it was plainly present. Required-but-nullable is
    the shape that forces the decoder to commit to an answer. Nothing instantiates this
    class in Python, so the absent defaults cost nothing.
    """

    value: str | None = Field(
        description="The value exactly as printed in the document, or null if absent.",
    )
    source_page: int = Field(
        description="1-indexed page the value was read from.",
    )
    source_span: str = Field(
        description="Short verbatim quote (under 80 chars) containing the value.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Your confidence in this value, 0.0 to 1.0.",
    )


class ExtractedField(BaseModel):
    """A field after validation and confidence blending. This is what we persist."""

    name: str
    value: str | None = None
    source_page: int | None = None
    source_span: str | None = None
    llm_confidence: float = 0.5
    ocr_quality: float = 1.0
    validation_status: ValidationStatus = "not_applicable"
    validation_message: str | None = None
    confidence: float = 0.0          # the blended score
    required: bool = True
    kind: str = "text"
    entity_id: str | None = None     # roadmap item 2: fraud-ring graph keys
    # Both set when a rule in extract/corrections.py changed the model's answer, else None.
    # Kept so that a reviewer can see what the model said and why it is not what is stored.
    model_value: str | None = None
    changed_by_rule: str | None = None


class PageSignals(BaseModel):
    """Per-page ingestion signals. Also the capture surface for roadmap items 4 and 7."""

    page_number: int
    char_count: int = 0
    used_ocr: bool = False
    ocr_confidence: float | None = None   # mean tesseract word confidence, 0..1
    image_path: str | None = None         # masked before it is written
    # clean | masked | withheld, or None when no image was made. A withheld page is stored
    # as a placeholder, and image_note says why.
    image_status: str | None = None
    image_note: str | None = None
    script: str | None = None             # detected script, for vernacular work
    language: str | None = None
    ocr_engine: str | None = None         # which engine read this page, or None


class ExtractedDocument(BaseModel):
    """The audit-ready output artifact for one document."""

    doc_id: str
    source_path: str
    # Of the original file, which is not kept. It is also in the audit log, so a file shown
    # to us later can be proved to be, or not to be, the one that was processed.
    source_sha256: str | None = None
    doc_type: str
    doc_type_label: str = ""
    classified_by: str = "rules"              # rules | llm | forced
    classifier_confidence: float = 1.0
    fields: list[ExtractedField] = []
    pages: list[PageSignals] = []
    document_confidence: float = 0.0
    requires_review: bool = False
    review_reasons: list[str] = []
    # Provenance. Every artifact states how it was produced, so a number can always
    # be traced back to the run that produced it.
    # Verified at ingestion on the raw text, the only point at which the full Aadhaar
    # exists. None when the document contains no Aadhaar.
    aadhaar_checksum_valid: bool | None = None
    mode: str = "unknown"                     # ollama | mock | anthropic | replay
    model: str = ""
    prompt_version: str = ""
    git_sha: str = ""
    latency_s: float = 0.0          # whole-pipeline wall clock for this document
    # Model inference time only. Preserved through the response cache, so a cached
    # re-run still reports the latency the model actually took rather than the ~1s the
    # cache lookup took. Reporting the cached wall clock as latency would understate
    # inference cost by two orders of magnitude.
    model_latency_s: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit: bool = False
    errors: list[str] = []

    def field(self, name: str) -> ExtractedField | None:
        return next((f for f in self.fields if f.name == name), None)

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Document type catalogue
# ---------------------------------------------------------------------------

_PAN = DocTypeSpec(
    key="kyc_pan",
    label="PAN Card",
    regulation="RBI KYC Master Direction - Officially Valid Document",
    keywords=("permanent account number", "income tax department", "pan", "govt. of india"),
    fields=(
        FieldSpec("full_name", "Cardholder's full name", "name"),
        FieldSpec("father_name", "Father's name", "name", required=False),
        FieldSpec("date_of_birth", "Date of birth as printed", "date"),
        FieldSpec("pan_number", "The 10-character PAN, e.g. ABCDE1234F", "pan"),
    ),
)

_AADHAAR = DocTypeSpec(
    key="kyc_aadhaar",
    label="Aadhaar",
    regulation="RBI KYC Master Direction - Officially Valid Document",
    keywords=("aadhaar", "unique identification authority", "uidai", "enrolment no"),
    fields=(
        FieldSpec("full_name", "Holder's full name", "name"),
        FieldSpec("date_of_birth", "Date of birth or year of birth", "date"),
        FieldSpec("gender", "Gender as printed", "text", required=False),
        # Extracted, then masked to the last 4 digits before the text is used.
        FieldSpec("aadhaar_number", "The 12-digit Aadhaar number as printed", "aadhaar"),
        FieldSpec("address", "Full postal address", "address", required=False),
    ),
)

_PASSPORT = DocTypeSpec(
    key="kyc_passport",
    label="Passport",
    regulation="RBI KYC Master Direction - Officially Valid Document",
    keywords=("passport", "republic of india", "place of issue", "date of expiry"),
    fields=(
        FieldSpec("full_name", "Holder's full name", "name"),
        FieldSpec("passport_number", "Passport number, e.g. P1234567", "passport"),
        FieldSpec("date_of_birth", "Date of birth", "date"),
        FieldSpec("date_of_issue", "Date of issue", "date", required=False),
        FieldSpec("date_of_expiry", "Date of expiry", "date"),
        FieldSpec("place_of_issue", "Place of issue", "text", required=False),
    ),
)

_ADDRESS_PROOF = DocTypeSpec(
    key="kyc_address_proof",
    label="Address Proof (Utility Bill)",
    regulation="RBI KYC Master Direction - deemed OVD for address",
    keywords=("electricity bill", "utility", "consumer no", "billing period", "units consumed"),
    fields=(
        FieldSpec("full_name", "Account holder's name", "name"),
        FieldSpec("address", "Service address", "address"),
        FieldSpec("bill_date", "Bill or statement date", "date"),
        FieldSpec("service_provider", "Utility company name", "text", required=False),
        FieldSpec("consumer_number", "Consumer or account number", "account", required=False),
    ),
)

_LOAN = DocTypeSpec(
    key="loan_agreement",
    label="Loan Agreement",
    regulation="RBI Fair Practices Code - Key Facts Statement",
    keywords=("loan agreement", "borrower", "equated monthly", "emi", "sanction", "tenure"),
    fields=(
        FieldSpec("borrower_name", "Primary borrower's full name", "name"),
        FieldSpec("co_applicant_name", "Co-applicant's name", "name", required=False),
        FieldSpec("loan_account_number", "Loan account number", "account"),
        FieldSpec("principal_amount", "Sanctioned principal in rupees", "amount"),
        FieldSpec("annual_interest_rate", "Annual interest rate percent", "rate"),
        FieldSpec("tenure_months", "Tenure in months", "int"),
        FieldSpec("emi_amount", "Equated monthly instalment in rupees", "amount"),
        FieldSpec("sanction_date", "Date of sanction", "date"),
        FieldSpec("bank_name", "Lending bank name", "text", required=False),
        FieldSpec("ifsc_code", "Branch IFSC code", "ifsc", required=False),
    ),
)

_CLAIM = DocTypeSpec(
    key="insurance_claim",
    label="Insurance Claim Form",
    regulation="IRDAI (Protection of Policyholders' Interests) - claim settlement",
    keywords=("claim form", "policy no", "insured", "nominee", "date of incident", "sum insured"),
    fields=(
        FieldSpec("insured_name", "Name of the insured person", "name"),
        FieldSpec("policy_number", "Policy number", "account"),
        FieldSpec("claim_number", "Claim reference number", "account"),
        FieldSpec("claim_amount", "Amount claimed in rupees", "amount"),
        FieldSpec("sum_insured", "Sum insured in rupees", "amount", required=False),
        FieldSpec("incident_date", "Date of the incident or hospitalisation", "date"),
        FieldSpec("claim_date", "Date the claim was filed", "date"),
        FieldSpec("nominee_name", "Nominee's name", "name", required=False),
        FieldSpec("hospital_or_garage", "Treating hospital or repairing garage", "text", required=False),
        FieldSpec("ifsc_code", "IFSC for claim payout", "ifsc", required=False),
    ),
)

DOC_TYPES: dict[str, DocTypeSpec] = {
    s.key: s for s in (_PAN, _AADHAAR, _PASSPORT, _ADDRESS_PROOF, _LOAN, _CLAIM)
}

KYC_TYPES = ("kyc_pan", "kyc_aadhaar", "kyc_passport", "kyc_address_proof")
UNKNOWN_TYPE = "unknown"


def spec(doc_type: str) -> DocTypeSpec:
    if doc_type not in DOC_TYPES:
        raise KeyError(f"unknown doc_type {doc_type!r}; known: {sorted(DOC_TYPES)}")
    return DOC_TYPES[doc_type]


# ---------------------------------------------------------------------------
# Dynamic extraction models
# ---------------------------------------------------------------------------

_MODEL_CACHE: dict[str, type[BaseModel]] = {}


def extraction_model(doc_type: str) -> type[BaseModel]:
    """Build (and cache) the Pydantic model the LLM must fill for ``doc_type``."""
    if doc_type in _MODEL_CACHE:
        return _MODEL_CACHE[doc_type]
    s = spec(doc_type)
    definitions: dict[str, Any] = {
        f.name: (FieldExtraction, Field(description=f.description)) for f in s.fields
    }
    model = create_model(f"{doc_type.title().replace('_', '')}Extraction", **definitions)
    _MODEL_CACHE[doc_type] = model
    return model


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve ``$ref``/``$defs`` into an inlined schema.

    Ollama converts a JSON schema into a decoding grammar. Inlining removes any
    dependency on how well a given server version follows ``$ref`` indirection, which
    is the difference between constrained decoding working and silently degrading to
    free-form text.
    """
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"]
                name = ref.rsplit("/", 1)[-1]
                target = defs.get(name)
                if target is None:
                    raise ValueError(f"unresolvable $ref: {ref}")
                merged = walk({k: v for k, v in target.items()})
                # Preserve any sibling keys (e.g. a description on the reference).
                for key, value in node.items():
                    if key != "$ref":
                        merged[key] = walk(value)
                return merged
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    out = walk(schema)
    out.pop("$defs", None)
    return out


def extraction_json_schema(doc_type: str) -> dict[str, Any]:
    """Inlined JSON schema for constrained decoding."""
    return _inline_refs(extraction_model(doc_type).model_json_schema())
