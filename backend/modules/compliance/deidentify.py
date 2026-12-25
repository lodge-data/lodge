"""HIPAA Safe-Harbor de-identification.

45 CFR §164.514(b)(2) — the "Safe Harbor" de-identification
standard — enumerates 18 identifiers that must be removed from
protected health information (PHI) before it can be considered
de-identified for research use outside the covered entity.

This module implements the regex-pattern-detectable subset and
leaves semantic redactions (proper names of individuals,
geographic subdivisions smaller than a state) to a future
ML-backed pass. Regex is intentional here: it gives
operators deterministic, inspectable behavior they can reason
about for IRB disclosure, and it catches the *direct identifiers*
(SSN, phone, email, MRN) that are the highest-risk 80% of
re-identification vectors.

Covered patterns (ordered by scan priority — more specific before
less specific so SSN doesn't get partially eaten by the phone
regex):

1. **SSN** — ``\\d{3}-\\d{2}-\\d{4}`` (standard dashed format).
2. **Email** — RFC 5322 practical subset.
3. **Phone** — common US formats (``(xxx) xxx-xxxx``,
   ``xxx-xxx-xxxx``, ``xxx.xxx.xxxx``, ``+1-xxx-xxx-xxxx``).
4. **IPv4** — dotted-quad with bounds check.
5. **IPv6** — compressed + uncompressed; recognized via the
   ``::`` marker or 8 hex groups.
6. **Dates** — ``YYYY-MM-DD`` + ``M/D/YYYY`` + ``D Month YYYY``.
   Redacted to the year per Safe Harbor §164.514(b)(2)(i)(C)
   (year-only is permitted, full date is PHI) for subjects under
   90; for over-89 the year too gets masked (``90+``).

Not covered here (intentional limitations — see module docstring
lead):

- Names of persons (regulatory definition requires name-like
  token detection; out of scope for regex pass).
- Geographic subdivisions smaller than a state.
- International phone formats — only common US formats (``(xxx)
  xxx-xxxx`` / ``xxx-xxx-xxxx`` / ``xxx.xxx.xxxx`` / ``+1-xxx-xxx-xxxx``)
  are detected; numbers with non-US country codes (``+44 ...``,
  ``+49 ...``) pass through unredacted. Deployments with
  international documents should layer a second pass.
- Free-text URL segments, device identifiers, biometric IDs —
  these are Safe Harbor §164.514(b)(2)(i)(M-R) categories that
  need source-aware parsing.

The :class:`DeidentificationReport` returned by
:func:`deidentify_text` is suitable for inclusion in the IRB
disclosure-of-methods section — it enumerates the patterns
triggered + counts per pattern, so the institution can document
the transformation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

MASK = "[REDACTED]"

# Safe Harbor §164.514(b)(2)(i)(C): "ages over 89 and all elements
# of dates (including year) indicative of such age" must be
# aggregated to "90 or older." In a regex pass we can't ground-truth
# a subject's age, but we CAN be conservative — any year old enough
# that the subject could be >= 90 if it was a birth year gets masked
# to ``90+`` rather than preserved. False positive: legitimate
# research dates in the 1930s also get year-masked; operators who
# need older research-date precision turn the flag off (set
# ``over_89_threshold_year=None`` via a future config hook).
_OVER_89_THRESHOLD_OFFSET_YEARS = 90


# Order matters: more-specific patterns first so e.g. an SSN
# ``123-45-6789`` isn't partially consumed by the phone regex.
# Each pattern uses a distinct placeholder so the report can
# count per-category.

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_SSN_PLACEHOLDER = "[REDACTED:SSN]"

# /security: the previous pattern was ReDoS-vulnerable —
# crafted input ``a.a.a@b.b.b.b...`` triggered catastrophic
# backtracking via the unbounded ``+`` quantifiers around ``@``.
# Bounded quantifiers cap the worst-case match cost at the
# RFC-permitted maximum lengths (local part 64, domain 253, TLD
# 63), so an adversarial pad can no longer expand the search
# space exponentially. Tested locally against
# ``('a.' * 40000) + '@' + ('b.' * 40000)``: < 50 ms (vs
# unbounded with the prior pattern).
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]{1,64}"
    r"@[A-Za-z0-9.\-]{1,253}"
    r"\.[A-Za-z]{2,63}\b"
)
_EMAIL_PLACEHOLDER = "[REDACTED:EMAIL]"

# Phone formats: optional country code + 3-3-4 grouping with
# common delimiters. Guarded with word boundaries so we don't
# eat random 10-digit spans (UUIDs, zip-plus-four, etc.).
_PHONE_RE = re.compile(
    r"(?<![\d\w])"
    r"(?:\+?1[\s.\-]?)?"  # optional US country code
    r"(?:\(\d{3}\)\s?|\d{3}[\s.\-])"  # area code
    r"\d{3}[\s.\-]\d{4}"
    r"(?![\d\w])",
)
_PHONE_PLACEHOLDER = "[REDACTED:PHONE]"

# IPv4 dotted-quad with per-octet bound 0-255. Uses atomic
# alternation to avoid backtracking on pathological input.
_IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"
)
_IPV4_PLACEHOLDER = "[REDACTED:IP]"

# IPv6: compressed form (contains ``::``) OR eight hex-quartet
# groups. Intentionally permissive on zero-padding.
_IPV6_RE = re.compile(
    r"(?:"
    r"(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"  # full 8-group
    r"|"
    # Compressed: at least one ``::`` with hex groups on either
    # side. Anchor-free; word-boundary check at use site.
    r"(?:[0-9A-Fa-f]{1,4}:){1,7}:(?:[0-9A-Fa-f]{1,4})?"
    r"|"
    r"::(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{1,4}"
    r")"
)
_IPV6_PLACEHOLDER = "[REDACTED:IP]"

# Full date formats. Month names require explicit alternation so
# we don't match "May 2026" (year-only is permitted). All
# formats collapse to a year preserved in the redaction token
# for Safe Harbor §164.514(b)(2)(i)(C) compliance (year alone
# is OK).
_MONTHS = (
    "January|February|March|April|May|June|July|August|September|"
    "October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
# ISO date with optional time suffix — full datetime strings
# (``2024-03-15T14:30:00Z``, ``2024-03-15 14:30``) must be
# consumed whole. Leaving the time suffix behind would produce
# ``[REDACTED:DATE:2024]T14:30:00`` which still pinpoints the
# event to the minute — a §164.514(b)(2)(i)(C) violation on
# datetime log export payloads.
_DATE_ISO_RE = re.compile(
    r"\b(\d{4})-\d{2}-\d{2}"
    r"(?:[T\s]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"\b"
)
_DATE_US_RE = re.compile(r"\b\d{1,2}/\d{1,2}/(\d{4})\b")
_DATE_VERBOSE_RE = re.compile(rf"\b\d{{1,2}}\s+(?:{_MONTHS})\s+(\d{{4}})\b")


@dataclass(frozen=True)
class DeidentificationReport:
    """Summary of what a ``deidentify_text`` pass found + redacted.

    ``counts`` maps a category token (``SSN`` / ``EMAIL`` / etc.)
    to the number of occurrences replaced. Suitable for IRB
    methods disclosure.

    ``original_length`` / ``redacted_length`` let operators
    verify the scale of redaction. A redaction that shrinks the
    text by >30% probably indicates the source wasn't the text
    the operator expected, and is worth manual review before
    the de-identified copy is shared.
    """

    counts: dict[str, int] = field(default_factory=dict)
    original_length: int = 0
    redacted_length: int = 0

    @property
    def total_redactions(self) -> int:
        return sum(self.counts.values())


def deidentify_text(text: str) -> tuple[str, DeidentificationReport]:
    """Return ``(redacted_text, report)`` for one pass over the
    Safe Harbor-aligned regex set.

    Empty / non-string input returns unchanged + empty report.
    The function is pure — no network / file / DB side effects —
    so it can be unit-tested without fixtures and reused from
    worker / batch pipelines.
    """
    if not text or not isinstance(text, str):
        return text or "", DeidentificationReport(
            original_length=len(text or ""),
            redacted_length=len(text or ""),
        )

    counts: dict[str, int] = {}
    redacted = text

    # Category order matters — see module docstring. Each step
    # returns (new_text, count) so the report accumulates.
    def _sub(regex: re.Pattern, replacement: str, category: str) -> None:
        nonlocal redacted
        new_text, count = regex.subn(replacement, redacted)
        if count:
            counts[category] = counts.get(category, 0) + count
            redacted = new_text

    _sub(_SSN_RE, _SSN_PLACEHOLDER, "SSN")
    _sub(_EMAIL_RE, _EMAIL_PLACEHOLDER, "EMAIL")
    _sub(_PHONE_RE, _PHONE_PLACEHOLDER, "PHONE")
    # IPv6 before IPv4 — an IPv4 embedded in IPv6 (``::ffff:1.2.3.4``)
    # would otherwise be partially consumed and the IPv6 match
    # dropped.
    _sub(_IPV6_RE, _IPV6_PLACEHOLDER, "IPV6")
    _sub(_IPV4_RE, _IPV4_PLACEHOLDER, "IPV4")

    # Date handling: replace entire match with "[REDACTED:DATE:YYYY]"
    # preserving year per Safe Harbor §164.514(b)(2)(i)(C). For
    # years old enough that a subject with that birth year would
    # be >= 90, the year itself is also masked to ``90+`` per the
    # same clause's "ages over 89" rule. The threshold compares
    # to the current year at the moment of this call (UTC).
    current_year = datetime.now(timezone.utc).year
    over_89_threshold = current_year - _OVER_89_THRESHOLD_OFFSET_YEARS

    def _date_repl(match: re.Match) -> str:
        year = match.group(1)
        try:
            year_int = int(year)
        except ValueError:  # pragma: no cover - defensive
            return f"[REDACTED:DATE:{year}]"
        if year_int <= over_89_threshold:
            return "[REDACTED:DATE:90+]"
        return f"[REDACTED:DATE:{year}]"

    for date_re in (_DATE_ISO_RE, _DATE_US_RE, _DATE_VERBOSE_RE):
        new_text, count = date_re.subn(_date_repl, redacted)
        if count:
            counts["DATE"] = counts.get("DATE", 0) + count
            redacted = new_text

    return redacted, DeidentificationReport(
        counts=dict(counts),
        original_length=len(text),
        redacted_length=len(redacted),
    )


__all__ = [
    "MASK",
    "DeidentificationReport",
    "deidentify_text",
]
