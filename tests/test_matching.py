"""Kind-aware value matching.

If these rules are wrong, every headline accuracy number is wrong, so they are pinned
down explicitly rather than trusted.
"""

from __future__ import annotations

import pytest

from clauseiq.evaluation.matching import values_match


class TestNumericKinds:
    @pytest.mark.parametrize("predicted,expected", [
        ("25,00,000", "Rs. 25,00,000"),       # the model strips the currency prefix
        ("Rs. 5,00,000", "500000"),
        ("500000.00", "Rs. 5,00,000"),
    ])
    def test_amounts_compare_numerically(self, predicted, expected):
        assert values_match("amount", predicted, expected).matched

    def test_different_amounts_do_not_match(self):
        r = values_match("amount", "40,464", "Rs. 41,000")
        assert not r.matched and r.kind == "wrong_value"

    def test_rate_ignores_the_per_annum_suffix(self):
        assert values_match("rate", "11.26%", "11.26% per annum").matched

    def test_int_ignores_the_months_suffix(self):
        assert values_match("int", "60", "60 months").matched

    def test_int_is_exact(self):
        assert not values_match("int", "60", "48 months").matched


class TestDates:
    def test_same_day_different_format_matches(self):
        assert values_match("date", "1969-07-07", "07/07/1969").matched

    def test_different_day_does_not_match(self):
        assert not values_match("date", "08/07/1969", "07/07/1969").matched

    def test_unparseable_falls_back_to_text(self):
        assert values_match("date", "whenever", "whenever").matched


class TestNamesAndAddresses:
    def test_case_and_honorific_ignored(self):
        assert values_match("name", "MR. ADVIK MAHARAJ", "Advik Maharaj").matched

    def test_token_order_is_significant_for_extraction(self):
        """Extraction matching is order-sensitive, on purpose.

        The extraction task is "record the value exactly as printed", so a reordered
        name is a deviation from the document and is scored as one. The *cross-document
        name validator* is order-insensitive, because there the question is "is this the
        same person?", which is a different question with a different right answer. The
        two living in different places is deliberate, not an inconsistency.
        """
        assert not values_match("name", "Mohanty Alok", "Alok Mohanty").matched

        from clauseiq.validate.rules import validate_name_match

        assert validate_name_match("Mohanty Alok Kumar", "Alok Kumar Mohanty").ok

    def test_ocr_dropped_spacing_still_matches(self):
        """RapidOCR returns "HardikSaini" for "Hardik Saini". Same name."""
        assert values_match("name", "HardikSaini", "Hardik Saini").matched

    def test_genuinely_different_names_do_not_match(self):
        assert not values_match("name", "Hardik Saini", "Rajesh Kumar").matched
        # One character apart, with spacing removed, must still fail.
        assert not values_match("name", "HardikSaini", "HardikSainj").matched

    def test_address_component_order_ignored(self):
        assert values_match(
            "address", "Flat 4B, MG Road, Pune", "flat 4-b mg rd pune"
        ).matched


class TestIdentifiers:
    def test_pan_case_insensitive(self):
        assert values_match("pan", "abcpe1234f", "ABCPE1234F").matched

    def test_aadhaar_compares_last_four_only(self):
        # Only the last four digits ever exist on either side.
        assert values_match("aadhaar", "XXXX XXXX 0832", "XXXX XXXX 0832").matched
        assert not values_match("aadhaar", "XXXX XXXX 1111", "XXXX XXXX 0832").matched


class TestNullHandling:
    def test_both_absent_is_a_true_negative(self):
        r = values_match("text", None, None)
        assert r.matched and r.kind == "true_negative"
        # Excluded from both precision and recall denominators.
        assert not r.counts_as_predicted and not r.counts_as_expected

    def test_missed_value_is_a_false_negative(self):
        r = values_match("text", None, "something")
        assert r.kind == "false_negative"
        assert r.counts_as_expected and not r.counts_as_predicted

    def test_invented_value_is_a_false_positive(self):
        r = values_match("text", "something", None)
        assert r.kind == "false_positive"
        assert r.counts_as_predicted and not r.counts_as_expected

    def test_wrong_value_counts_against_both(self):
        r = values_match("text", "a", "b")
        assert r.kind == "wrong_value"
        assert r.counts_as_predicted and r.counts_as_expected

    def test_whitespace_only_counts_as_absent(self):
        assert values_match("text", "   ", None).matched
