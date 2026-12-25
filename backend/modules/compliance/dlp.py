"""Data-loss prevention (DLP) scan hooks.

Pre-export and pre-publish scanner that detects sensitive
patterns in outgoing data without modifying it. The scanner:

- Runs the same Safe-Harbor regex set as :mod:`deidentify` so
  patterns stay in lockstep — adding SSN-international or
  passport-number to the de-id module automatically widens DLP
  too.
- Returns *counts only* per category. The matched text NEVER
  appears in the result, so the result can be dumped into an
  audit row without itself becoming a PHI/PII leak.
- Is read-only with no DB access or side effects. Caller owns
  audit emission so the same scanner can plug into export
  workers (operator-initiated, async) and publish endpoints
  (admin-initiated, synchronous) without coupling.

The block-mode flag in settings (``dlp_block_on_findings``)
gates whether a scan with findings raises a typed error; warn
mode (default) records the audit row but lets the operation
through. Operators tune this per deployment — research
institutions with explicit IRB de-id workflows want warn mode;
deployments handling raw EHR exports want block mode.

Why pattern-counts-only is non-negotiable: an audit feed reader
must NOT have access to the matched strings. If we recorded the
matched SSN values "for forensic correlation," the audit log
would itself be a PHI dump regulated by §164.508 and would need
its own retention/access regime. Counts give operators every
signal they need to investigate (scope, category, surface)
without re-enacting the leak.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from backend.modules.compliance.deidentify import (
    _DATE_ISO_RE,
    _DATE_US_RE,
    _DATE_VERBOSE_RE,
    _EMAIL_RE,
    _IPV4_RE,
    _IPV6_RE,
    _PHONE_RE,
    _SSN_RE,
)

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.core.auth.base import AuthUser

logger = logging.getLogger(__name__)


# Surface tokens used in audit emission. Stable strings — the audit
# pipeline keys metrics on these, so renaming is a breaking change
# for downstream dashboards.
SURFACE_TENANT_EXPORT = "tenant_export"
SURFACE_USER_EXPORT = "user_export"
SURFACE_PUBLICATION = "publication"
SURFACE_ADHOC = "adhoc"
SURFACE_ORGANIZATION_EXPORT = "organization_export"


# Per-category regex pinned to deidentify's source of truth. Importing
# the underscored attributes is a deliberate choice — the alternative
# (duplicating the patterns here) would let DLP and de-id drift in
# coverage. The two surfaces MUST detect the same patterns; differences
# are bugs, not features.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SSN", _SSN_RE),
    ("EMAIL", _EMAIL_RE),
    ("PHONE", _PHONE_RE),
    ("IPV6", _IPV6_RE),
    ("IPV4", _IPV4_RE),
    ("DATE_ISO", _DATE_ISO_RE),
    ("DATE_US", _DATE_US_RE),
    ("DATE_VERBOSE", _DATE_VERBOSE_RE),
)


class DlpBlockedError(Exception):
    """Raised when the scanner finds matches and block mode is on.

    Carries the underlying :class:`DlpScanResult` so the caller can
    surface category counts (NOT matched text) in the user-facing
    error response. Endpoints map this to HTTP 409.
    """

    def __init__(self, result: "DlpScanResult", message: Optional[str] = None) -> None:
        super().__init__(
            message or f"DLP block: {result.total_count} sensitive pattern(s) detected"
        )
        self.result = result


@dataclass(frozen=True)
class DlpScanResult:
    """Counts-by-category summary of a single scan.

    ``findings`` maps category token (``SSN``, ``EMAIL``, etc.) to
    occurrence count. Empty dict when nothing matched. The matched
    strings are NEVER recorded — the dataclass is by design audit-
    safe to JSON-serialize and emit through ``record_event``.

    ``scanned_bytes`` is the byte-length of the input that was
    actually scanned, useful for capacity-planning the scan
    overhead in worker logs.

    ``has_findings`` is the boolean "anything matched" projection
    operators reach for; total_count is the sum across categories.
    """

    findings: dict[str, int] = field(default_factory=dict)
    scanned_bytes: int = 0
    truncated: bool = False

    @property
    def total_count(self) -> int:
        return sum(self.findings.values())

    @property
    def has_findings(self) -> bool:
        return self.total_count > 0

    def to_dict(self) -> dict[str, object]:
        return {
            "findings": dict(self.findings),
            "total_count": self.total_count,
            "scanned_bytes": self.scanned_bytes,
            "truncated": self.truncated,
        }


# Cap so a single huge bundle can't tie up a worker on regex-scan
# alone. 10 MiB is generous — typical text payloads are kilobytes.
# A bundle that exceeds the cap is scanned up to the cap and the
# result is flagged ``truncated=true`` so an operator knows the
# scan was incomplete and can re-run with a higher cap or de-id
# upstream. Choice of "scan partial + flag" over "refuse outright"
# matches the warn-by-default posture of the rest of the module —
# refusal would block a legitimate large export on the basis of
# "we didn't look hard enough."
_DEFAULT_MAX_BYTES = 10 * 1024 * 1024


def scan_text(text: str, *, max_bytes: int = _DEFAULT_MAX_BYTES) -> DlpScanResult:
    """Run the Safe-Harbor regex set over ``text`` and return a
    counts-only result.

    Pure function — no DB access, no network, no side effects.
    Safe to call from any layer.

    Empty / non-string input returns an empty result rather than
    raising, so callers can pass already-serialized payloads
    without an explicit type check at every call site.

    A text exceeding ``max_bytes`` is scanned up to the cap and
    the result is marked ``truncated=true``. The remainder is
    NOT silently dropped from a compliance perspective — the
    caller's audit row still records the truncated flag and the
    operator can re-run with a higher cap.
    """
    if not text or not isinstance(text, str):
        return DlpScanResult()

    truncated = False
    if len(text) > max_bytes:
        text = text[:max_bytes]
        truncated = True

    findings: dict[str, int] = {}
    for category, pattern in _PATTERNS:
        # Use ``finditer`` rather than ``findall`` to avoid
        # materializing every match string in memory — for a
        # 10 MiB input with thousands of email addresses,
        # ``findall`` would eat hundreds of megabytes of
        # heap. ``finditer`` walks lazily and we only count.
        count = sum(1 for _ in pattern.finditer(text))
        if count:
            findings[category] = count

    return DlpScanResult(
        findings=findings,
        scanned_bytes=len(text),
        truncated=truncated,
    )


def scan_payload(payload: object, *, max_bytes: int = _DEFAULT_MAX_BYTES) -> DlpScanResult:
    """Scan a Python object by serializing to JSON and running
    :func:`scan_text` over the result.

    Convenience for the export + publish hooks which carry dicts
    of nested rows. JSON serialization preserves all string
    content (including nested values) in a single linear scan
    surface — regex patterns don't care whether ``"foo@bar.com"``
    appears as a top-level value or buried inside a nested array.

    Non-serializable objects fall back to ``str()`` rather than
    raising — the scan is best-effort hygiene, not a strict-input
    contract. A caller passing exotic types pays a coarser scan
    rather than an exception.
    """
    import json

    try:
        serialized = json.dumps(payload, default=str)
    except (TypeError, ValueError) as exc:
        logger.warning("dlp scan_payload fell back to str(): %s", exc)
        serialized = str(payload)
    return scan_text(serialized, max_bytes=max_bytes)


def apply_dlp_check(
    payload: object,
    *,
    surface: str,
    target_id: Optional[str] = None,
    session: Optional["Session"] = None,
    actor: Optional["AuthUser"] = None,
) -> DlpScanResult:
    """Scan ``payload``, emit a ``dlp.scan`` audit row, and raise
    :class:`DlpBlockedError` if block mode is enabled in settings.

    Returns the scan result either way so the caller can include
    the counts in its own response (e.g. an export endpoint can
    surface "{n} findings logged" in the success body without a
    second scan).

    The session is optional for testability — when None, audit
    emission is skipped (the scan still runs and the block-on-
    findings semantics still apply). Production callers always
    pass the live session. DLP audit writes are required: an export or
    publication may not proceed without a durable scan or scan-disabled
    event.
    """
    from backend.config import settings

    if not settings.dlp_scan_enabled:
        record_dlp_scan_disabled(surface=surface, target_id=target_id, session=session, actor=actor)
        return DlpScanResult()

    return enforce_dlp_result(
        scan_payload(payload), surface=surface, target_id=target_id, session=session, actor=actor
    )


def record_dlp_scan_disabled(
    *,
    surface: str,
    target_id: Optional[str] = None,
    session: Optional["Session"] = None,
    actor: Optional["AuthUser"] = None,
) -> None:
    """Record that a DLP surface was reached with scanning turned off.

    /security: an admin who disables DLP must still leave a forensic trail,
    so the audit feed shows exactly which exports and publishes ran with DLP
    off.
    """
    if session is None:
        return
    from backend.core.ops.audit_log import record_event

    record_event(
        session=session,
        event_type="dlp.scan_disabled",
        actor=actor,
        outcome="success",
        target_type=surface,
        target_id=target_id,
        details={"dlp_scan_enabled": False},
        required=True,
    )


def merge_dlp_results(first: DlpScanResult, second: DlpScanResult) -> DlpScanResult:
    """Combine two scans of disjoint parts of one outgoing payload.

    Export workers scan row by row so no single scan reaches the size cap;
    the merged result is what the export's audit row and block policy see.
    """
    findings = dict(first.findings)
    for category, count in second.findings.items():
        findings[category] = findings.get(category, 0) + count
    return DlpScanResult(
        findings=findings,
        scanned_bytes=first.scanned_bytes + second.scanned_bytes,
        truncated=first.truncated or second.truncated,
    )


def enforce_dlp_result(
    result: DlpScanResult,
    *,
    surface: str,
    target_id: Optional[str] = None,
    session: Optional["Session"] = None,
    actor: Optional["AuthUser"] = None,
) -> DlpScanResult:
    """Record a finished scan and apply block mode, exactly as
    :func:`apply_dlp_check` does for a payload it scanned itself."""
    from backend.config import settings

    # /security: a bundle that exceeded the size cap was scanned
    # only partially. Even if findings are empty in the scanned
    # prefix, the unsampled tail might carry PHI. Force the audit
    # outcome to "failure" so dashboards alert on truncated scans
    # the same way they alert on findings, and so block mode
    # refuses on truncation. Operators who deliberately allow
    # large bundles can raise the cap; they shouldn't get a
    # silent "clean scan" when the scan was incomplete.
    if result.truncated and not result.has_findings:
        # Synthesize a marker finding so the downstream block-mode
        # branch fires AND the audit outcome lands as failure.
        result = DlpScanResult(
            findings={"TRUNCATED_INCOMPLETE_SCAN": 1},
            scanned_bytes=result.scanned_bytes,
            truncated=True,
        )

    # Required audit emission. Surface this BEFORE the block check so a
    # blocked export still produces a visible record of what triggered
    # the block.
    if session is not None:
        from backend.core.ops.audit_log import record_event

        record_event(
            session=session,
            event_type="dlp.scan",
            actor=actor,
            outcome="failure" if result.has_findings else "success",
            target_type=surface,
            target_id=target_id,
            details=result.to_dict(),
            required=True,
        )

    if result.has_findings and settings.dlp_block_on_findings:
        raise DlpBlockedError(result)

    return result


__all__ = [
    "SURFACE_ADHOC",
    "SURFACE_ORGANIZATION_EXPORT",
    "SURFACE_PUBLICATION",
    "SURFACE_TENANT_EXPORT",
    "SURFACE_USER_EXPORT",
    "DlpBlockedError",
    "DlpScanResult",
    "apply_dlp_check",
    "enforce_dlp_result",
    "merge_dlp_results",
    "record_dlp_scan_disabled",
    "scan_payload",
    "scan_text",
]
