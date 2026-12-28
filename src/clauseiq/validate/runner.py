"""Apply rule validators across a document's extracted fields.

Two kinds of check run here. Per-field checks (does this look like a PAN?) and
cross-field or reference checks (does the stated instalment reconcile with the
principal, rate and tenure? does this name match the one supplied
reference name?). Documents are not compared with each other.

The cross-field checks are the ones that catch the defects a per-field check cannot see,
and they are attached to the field a reviewer would want to look at: an instalment that
does not reconcile is reported against ``emi_amount``, not against the document as a whole,
because that is the cell the reviewer has to correct.
"""

from __future__ import annotations

from datetime import date

from clauseiq.logging_setup import get_logger
from clauseiq.schemas import DocTypeSpec, ExtractedField
from clauseiq.validate.rules import ValidationResult, validate_emi, validate_field

log = get_logger("clauseiq.validate")

# Fields that should be cross-checked against the customer master name.
_NAME_FIELDS = (
    "full_name", "borrower_name", "insured_name", "applicant_name", "name",
)


def run_validators(
    fields: list[ExtractedField],
    spec: DocTypeSpec,
    *,
    reference_name: str | None = None,
    today: date | None = None,
) -> list[ExtractedField]:
    """Validate ``fields`` in place and return them."""
    by_name = {f.name: f for f in fields}
    values = {f.name: f.value for f in fields}

    from clauseiq.config import load_config

    cfg = load_config()
    max_age_days = int(cfg.get("validate.address_proof_max_age_days", 62))

    # Judge expiry and staleness against the corpus reference date, not the wall clock.
    # Otherwise a bill that is 60 days old today is 66 days old next week and the same
    # document silently changes from passing to failing, taking the evaluation numbers
    # with it. Callers may still override by passing `today`.
    if today is None:
        as_of = cfg.get("corpus.as_of_date", None)
        if as_of:
            today = date.fromisoformat(str(as_of))

    for f in fields:
        context: dict = {"today": today}
        # Only a proof-of-address document's own bill date has a recency window.
        if spec.key == "kyc_address_proof" and f.name == "bill_date":
            context["max_age_days"] = max_age_days
        # Only the primary name field is cross-checked. A co-applicant or nominee is a
        # different person by design, so comparing them to the customer master would
        # manufacture failures.
        if f.name in _NAME_FIELDS and reference_name:
            context["reference_name"] = reference_name
        result = validate_field(f.name, f.kind, f.value, context=context)
        f.validation_status = result.status
        f.validation_message = result.message

    # Loan arithmetic: a cross-field check reported against the instalment.
    if {"principal_amount", "annual_interest_rate", "tenure_months", "emi_amount"} <= set(by_name):
        emi_field = by_name["emi_amount"]
        emi_result: ValidationResult = validate_emi(
            values.get("principal_amount"),
            values.get("annual_interest_rate"),
            values.get("tenure_months"),
            values.get("emi_amount"),
        )
        # Do not let a reconciliation pass overwrite a prior format failure.
        if emi_field.validation_status != "fail":
            emi_field.validation_status = emi_result.status
            emi_field.validation_message = emi_result.message
        elif emi_result.status == "fail":
            emi_field.validation_message = (
                f"{emi_field.validation_message}; {emi_result.message}"
            )

    # Claim date sequencing: a claim cannot be intimated before the incident occurred.
    if {"incident_date", "claim_date"} <= set(by_name):
        from clauseiq.validate.rules import parse_indian_date

        incident = parse_indian_date(values.get("incident_date"))
        claimed = parse_indian_date(values.get("claim_date"))
        if incident and claimed and claimed < incident:
            field = by_name["claim_date"]
            field.validation_status = "fail"
            msg = (
                f"claim intimated {claimed.isoformat()}, before the incident on "
                f"{incident.isoformat()}"
            )
            field.validation_message = (
                f"{field.validation_message}; {msg}" if field.validation_message else msg
            )

    # A required field with no value is a failure, not merely an absence. This is what
    # turns a missing-field defect into something the confidence score reacts to.
    for f in fields:
        if f.required and (f.value is None or not str(f.value).strip()):
            f.validation_status = "fail"
            f.validation_message = "required field is missing"

    return fields
