"""Tests for HIPAA Safe-Harbor de-identification."""

from __future__ import annotations

import pytest

from backend.modules.compliance.deidentify import (
    DeidentificationReport,
    deidentify_text,
)

pytestmark = pytest.mark.unit


class TestPureFunctionContract:
    def test_empty_string_returns_empty(self) -> None:
        text, report = deidentify_text("")
        assert text == ""
        assert report.counts == {}
        assert report.total_redactions == 0

    def test_none_returns_empty(self) -> None:
        text, report = deidentify_text(None)  # type: ignore[arg-type]
        assert text == ""

    def test_no_phi_passes_through_untouched(self) -> None:
        original = "The patient responded well to treatment protocol 7A."
        redacted, report = deidentify_text(original)
        assert redacted == original
        assert report.counts == {}


class TestSSNPattern:
    def test_standard_format_redacted(self) -> None:
        text, report = deidentify_text("SSN: 123-45-6789 for intake form.")
        assert "123-45-6789" not in text
        assert "[REDACTED:SSN]" in text
        assert report.counts["SSN"] == 1

    def test_multiple_ssns_counted(self) -> None:
        text, report = deidentify_text("Primary 111-22-3333 secondary 444-55-6666.")
        assert "111-22-3333" not in text
        assert "444-55-6666" not in text
        assert report.counts["SSN"] == 2

    def test_non_ssn_dashed_numbers_preserved(self) -> None:
        """``2024-03-15`` (date) and zip+4 ``12345-6789`` must NOT
        match SSN — those are distinct-shape patterns the date
        regex and word-boundary logic exclude. Regression guard
        against over-eager SSN matching."""
        text, _ = deidentify_text("Zip: 12345-6789, nothing sensitive.")
        assert "12345-6789" in text  # preserved


class TestEmailPattern:
    def test_standard_email_redacted(self) -> None:
        text, report = deidentify_text(
            "Contact jane.doe+research@hospital.example.org for records."
        )
        assert "jane.doe+research@hospital.example.org" not in text
        assert "[REDACTED:EMAIL]" in text
        assert report.counts["EMAIL"] == 1

    def test_subdomain_email_redacted(self) -> None:
        text, _ = deidentify_text("mailto:a@b.c.d.edu")
        assert "@b.c.d.edu" not in text

    def test_non_email_at_preserved(self) -> None:
        """Twitter-style ``@username`` is NOT an email. Regression
        guard: if the regex were ``.+@.+``, every mention would
        get redacted."""
        text, report = deidentify_text("See @somebody on social media.")
        assert "EMAIL" not in report.counts


class TestPhonePattern:
    def test_parenthesized_us_format(self) -> None:
        text, report = deidentify_text("Call (415) 555-0100 to confirm.")
        assert "(415) 555-0100" not in text
        assert report.counts["PHONE"] == 1

    def test_dashed_us_format(self) -> None:
        text, report = deidentify_text("Reach me at 415-555-0100.")
        assert "415-555-0100" not in text
        assert report.counts["PHONE"] == 1

    def test_dotted_us_format(self) -> None:
        text, report = deidentify_text("Fax: 415.555.0100.")
        assert "415.555.0100" not in text
        assert report.counts["PHONE"] == 1

    def test_country_code_plus_one(self) -> None:
        text, report = deidentify_text("International: +1-415-555-0100.")
        assert "+1-415-555-0100" not in text
        assert report.counts["PHONE"] == 1

    def test_random_10_digit_span_preserved(self) -> None:
        """Guard against the phone regex eating unrelated 10-digit
        numbers (order IDs, invoice numbers). A bare ``1234567890``
        shouldn't match."""
        text, report = deidentify_text("Order ID 1234567890 on file.")
        assert "1234567890" in text  # preserved
        assert "PHONE" not in report.counts


class TestIPAddressPattern:
    def test_ipv4_dotted_quad_redacted(self) -> None:
        text, report = deidentify_text("Request from 192.168.1.100 logged.")
        assert "192.168.1.100" not in text
        assert report.counts.get("IPV4") == 1

    def test_ipv4_out_of_range_preserved(self) -> None:
        """An octet >255 isn't a valid IP and shouldn't be
        redacted. Regression guard on the octet bound-check."""
        text, _ = deidentify_text("Version 300.400.500.600 released.")
        assert "300.400.500.600" in text

    def test_ipv6_full_form_redacted(self) -> None:
        text, report = deidentify_text("Node 2001:0db8:85a3:0000:0000:8a2e:0370:7334 logged in.")
        assert "2001:0db8:85a3:0000:0000:8a2e:0370:7334" not in text
        assert report.counts.get("IPV6") == 1

    def test_ipv6_compressed_redacted(self) -> None:
        text, report = deidentify_text("Source ::1 (loopback).")
        # ``::1`` is a valid IPv6 literal but extremely short;
        # the compressed regex should still catch the ``::1``
        # form.
        assert "::1" not in text
        assert report.counts.get("IPV6") == 1


class TestDatePattern:
    def test_iso_date_redacted_preserving_year(self) -> None:
        text, report = deidentify_text("Admitted 2024-03-15.")
        assert "2024-03-15" not in text
        assert "[REDACTED:DATE:2024]" in text
        assert report.counts["DATE"] == 1

    def test_us_slash_date_redacted_preserving_year(self) -> None:
        text, report = deidentify_text("DOB 3/15/1985.")
        assert "3/15/1985" not in text
        assert "[REDACTED:DATE:1985]" in text
        assert report.counts["DATE"] == 1

    def test_verbose_date_redacted_preserving_year(self) -> None:
        text, report = deidentify_text("Visited 15 March 2024 for follow-up.")
        assert "15 March 2024" not in text
        assert "[REDACTED:DATE:2024]" in text
        assert report.counts["DATE"] == 1

    def test_iso_datetime_with_time_suffix_fully_redacted(self) -> None:
        """ISO 8601 datetimes (``2024-03-15T14:30:00Z``) must be
        consumed as a single unit — leaving the time suffix
        behind after date redaction would pinpoint events to the
        minute and violate §164.514(b)(2)(i)(C) on log exports."""
        text, report = deidentify_text("Event at 2024-03-15T14:30:00Z from the gateway.")
        assert "2024-03-15" not in text
        # No dangling time suffix.
        assert "14:30" not in text
        assert "T14" not in text
        assert "[REDACTED:DATE:2024]" in text
        assert report.counts["DATE"] == 1

    def test_iso_date_with_space_separator_fully_redacted(self) -> None:
        """``2024-03-15 14:30`` (postgres-style) is also a full
        datetime — time portion must be consumed."""
        text, _ = deidentify_text("Admitted 2024-03-15 14:30 for surgery.")
        assert "14:30" not in text
        assert "[REDACTED:DATE:2024]" in text

    def test_over_89_year_masked_to_90_plus(self) -> None:
        """Safe Harbor §164.514(b)(2)(i)(C) requires year-masking
        for subjects aged 90+. A birth year old enough that the
        subject could currently be >= 90 gets redacted to
        ``[REDACTED:DATE:90+]`` — the year itself is PHI for this
        cohort because it narrows the population enough to
        re-identify."""
        from datetime import datetime, timezone

        threshold = datetime.now(timezone.utc).year - 90
        old_year = threshold - 5
        text, report = deidentify_text(f"Born {old_year}-05-20.")
        assert f"{old_year}-05-20" not in text
        assert f"{old_year}" not in text  # year also masked
        assert "[REDACTED:DATE:90+]" in text
        assert report.counts["DATE"] == 1

    def test_under_90_year_preserved(self) -> None:
        """A recent year (can't possibly indicate age 90+) keeps
        the year per Safe Harbor. Regression guard: if the
        over-89 threshold check inverts, every date gets
        year-masked and research-date precision is lost."""
        from datetime import datetime, timezone

        recent = datetime.now(timezone.utc).year - 5
        text, _ = deidentify_text(f"Last visit {recent}-05-20.")
        assert f"[REDACTED:DATE:{recent}]" in text
        assert "90+" not in text

    def test_year_alone_preserved(self) -> None:
        """Safe Harbor §164.514(b)(2)(i)(C) permits year alone —
        ``2024`` is not PHI, ``2024-03-15`` is. Regression guard."""
        text, report = deidentify_text("Study conducted in 2024.")
        assert "2024" in text
        assert "DATE" not in report.counts


class TestReportShape:
    def test_counts_accumulate_across_categories(self) -> None:
        text = "Patient jane@example.com (SSN 123-45-6789) called 415-555-0100 on 2024-03-15."
        redacted, report = deidentify_text(text)
        assert report.counts["EMAIL"] == 1
        assert report.counts["SSN"] == 1
        assert report.counts["PHONE"] == 1
        assert report.counts["DATE"] == 1
        assert report.total_redactions == 4
        assert report.original_length == len(text)
        assert report.redacted_length == len(redacted)

    def test_is_frozen_dataclass(self) -> None:
        """Report is a frozen dataclass — its top-level fields
        can't be reassigned, which is the contract callers rely
        on for sharing the object as an immutable audit record.
        The inner ``counts`` dict is mutable by convention; Python
        doesn't have frozen dicts in the stdlib, so we rely on
        caller discipline for nested mutation."""
        report = DeidentificationReport(counts={"SSN": 1}, original_length=10, redacted_length=8)
        with pytest.raises(Exception):
            report.original_length = 999  # type: ignore[misc]


class TestIdempotence:
    def test_running_twice_yields_same_result(self) -> None:
        """A de-identified text re-run through the pass must
        produce no additional redactions — the placeholders
        themselves don't look like PHI, or we have a bug that
        would chain-replace on every pass."""
        once, _ = deidentify_text("SSN: 123-45-6789, email a@b.com, date 2024-03-15.")
        twice, report = deidentify_text(once)
        assert twice == once
        assert report.total_redactions == 0

    def test_placeholder_year_not_re_redacted(self) -> None:
        """``[REDACTED:DATE:2024]`` contains the year ``2024``
        which is 4 digits — must not get re-caught as an SSN /
        phone / date by a second pass."""
        redacted, _ = deidentify_text("Admitted 2024-03-15.")
        again, report = deidentify_text(redacted)
        assert again == redacted
        assert report.total_redactions == 0
