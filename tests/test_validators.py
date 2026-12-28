"""Rule validators. These are the pipeline's most trustworthy signal."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from clauseiq.validate.rules import (
    emi_for, is_valid_ifsc, is_valid_pan, name_similarity, parse_amount,
    parse_indian_date, validate_emi, validate_field, validate_ifsc, validate_name_match,
    validate_pan,
)

TODAY = date(2026, 10, 11)


class TestPan:
    @pytest.mark.parametrize("value", ["ABCPE1234F", "ZZZPM9999Z", "AAACH1234K"])
    def test_accepts_valid(self, value):
        assert is_valid_pan(value)
        assert validate_pan(value).ok

    @pytest.mark.parametrize("value", ["ABC1234F", "ABCDE12345", "abcde1234", ""])
    def test_rejects_malformed(self, value):
        assert not validate_pan(value).ok

    def test_rejects_unknown_holder_type_character(self):
        # The 4th character encodes holder category; X is not one.
        result = validate_pan("ABCXE1234F")
        assert result.status == "fail"
        assert "holder type" in (result.message or "")

    def test_reports_holder_type(self):
        assert "Individual" in (validate_pan("ABCPE1234F").message or "")
        assert "Company" in (validate_pan("ABCCE1234F").message or "")


class TestIfsc:
    def test_accepts_valid(self):
        assert is_valid_ifsc("HDFC0001234")
        assert validate_ifsc("HDFC0001234").ok

    def test_rejects_nonzero_fifth_character(self):
        # The 5th character is reserved and must be 0.
        assert validate_ifsc("HDFC1001234").status == "fail"

    def test_absent_is_not_applicable_not_failure(self):
        # No evidence either way must not be scored as verified-correct or as broken.
        assert validate_ifsc(None).status == "not_applicable"


class TestDates:
    @pytest.mark.parametrize("value,expected", [
        ("15/03/2024", date(2024, 3, 15)),
        ("15-03-2024", date(2024, 3, 15)),
        ("15 Mar 2024", date(2024, 3, 15)),
        ("2024-03-15", date(2024, 3, 15)),
    ])
    def test_parses_day_first_formats(self, value, expected):
        assert parse_indian_date(value) == expected

    def test_bare_year_becomes_midpoint(self):
        # Aadhaar often prints only a year of birth; rejecting it would mark a correct
        # extraction as a failure.
        assert parse_indian_date("1990") == date(1990, 7, 1)

    def test_unparseable_returns_none(self):
        assert parse_indian_date("not a date") is None

    def test_expiry_in_the_past_fails(self):
        result = validate_field(
            "date_of_expiry", "date", "01/01/2020", context={"today": TODAY}
        )
        assert result.status == "fail"

    def test_expiry_in_the_future_passes(self):
        assert validate_field(
            "date_of_expiry", "date", "01/01/2030", context={"today": TODAY}
        ).ok

    def test_future_issue_date_fails(self):
        assert validate_field(
            "sanction_date", "date", "01/01/2030", context={"today": TODAY}
        ).status == "fail"

    def test_stale_utility_bill_fails_only_when_a_window_is_given(self):
        stale = (TODAY - timedelta(days=300)).strftime("%d/%m/%Y")
        with_window = validate_field(
            "bill_date", "date", stale, context={"today": TODAY, "max_age_days": 62}
        )
        assert with_window.status == "fail"
        # The same old date on a sanction date is not an expiry problem.
        assert validate_field(
            "sanction_date", "date", stale, context={"today": TODAY}
        ).ok

    def test_fresh_utility_bill_passes(self):
        fresh = (TODAY - timedelta(days=20)).strftime("%d/%m/%Y")
        assert validate_field(
            "bill_date", "date", fresh, context={"today": TODAY, "max_age_days": 62}
        ).ok


class TestAmounts:
    @pytest.mark.parametrize("value,expected", [
        ("Rs. 5,00,000", 500000.0), ("500000", 500000.0),
        ("₹ 1,25,000.50", 125000.50), ("INR 7,500/-", 7500.0),
    ])
    def test_parses_indian_formats(self, value, expected):
        assert parse_amount(value) == pytest.approx(expected)

    def test_negative_amount_fails(self):
        assert validate_field("claim_amount", "amount", "-500").status == "fail"

    def test_implausible_rate_fails(self):
        assert validate_field("annual_interest_rate", "rate", "250%").status == "fail"
        assert validate_field("annual_interest_rate", "rate", "11.5%").ok


class TestEmi:
    def test_known_value(self):
        # 5,00,000 at 9.5% over 60 months is a standard reducing-balance figure.
        assert emi_for(500000, 9.5, 60) == pytest.approx(10500.93, abs=0.05)

    def test_zero_rate_degrades_to_division(self):
        assert emi_for(120000, 0.0, 12) == pytest.approx(10000.0)

    def test_rejects_nonpositive_tenure(self):
        with pytest.raises(ValueError):
            emi_for(100000, 10.0, 0)

    def test_reconciles_within_tolerance(self):
        emi = emi_for(500000, 9.5, 60)
        assert validate_emi(500000, 9.5, 60, round(emi)).ok

    def test_detects_mismatch(self):
        result = validate_emi(500000, 9.5, 60, 7000)
        assert result.status == "fail"
        assert "reconcile" in (result.message or "")

    def test_missing_input_is_not_applicable(self):
        # Cannot reconcile is not the same as does not reconcile.
        assert validate_emi(500000, None, 60, 10500).status == "not_applicable"


class TestNameMatching:
    def test_reordered_tokens_match(self):
        assert validate_name_match("Alok Kumar Mohanty", "Mohanty Alok Kumar").ok

    def test_honorific_is_ignored(self):
        assert name_similarity("Mr. Alok Mohanty", "Alok Mohanty") == pytest.approx(1.0)

    def test_different_person_fails(self):
        assert validate_name_match("Alok Mohanty", "Rajesh Sharma").status == "fail"

    def test_no_reference_is_not_applicable(self):
        assert validate_name_match("Alok Mohanty", None).status == "not_applicable"
