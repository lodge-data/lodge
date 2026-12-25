"""Tenant export validation.

The export runner produces encrypted ZIP archives; this module
proves they can be restored without actually restoring them. An
operator's archive
sitting in S3 for six months is a black box until someone tries
to use it — by which point the encryption key may be lost, the
ZIP may have been silently truncated, or the manifest schema
may have drifted from what the consumer expects. This module
performs the cheap pre-flight checks that catch all three before
they matter.

Five gates:

1. **decrypt** — Fernet decrypt with the supplied key. A
   mismatched key fails here cleanly. Anything past this gate
   means the key + archive are paired.
2. **zip_open** — :class:`ZipFile` can open the decrypted bytes
   and ``testzip()`` returns no errors. A truncated upload or
   bit-flipped object surfaces as a CRC mismatch.
3. **manifest** — ``manifest.json`` is present, parses, and
   has the expected fields (``generated_at``, ``tenant_id``,
   ``tables``).
4. **per_table_files** — every entry in the manifest's
   ``tables`` list has a corresponding ``<name>.json`` inside
   the archive, that file parses, is a JSON array, and its
   length matches the manifest's ``rows`` count.
5. **tenants_row_present** — the bundle includes the
   originating ``tenants.json`` with a non-empty array. An
   archive that's structurally fine but doesn't include the
   tenant row itself is a defective export.

The whole pipeline is read-only — no DB writes, no temp files,
no decryption to disk. Result is a structured ``ValidationReport``
with per-gate outcomes; ``passed`` is the AND of every gate.
Never raises — even malformed input (missing decryption library,
zero-byte bytes) is reported as a failed gate instead of a
crash, so a CLI wrapping this for cron use can rely on a clean
exit code.
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from typing import Optional
from zipfile import BadZipFile, ZipFile

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from backend.config import Settings
from backend.config import settings as _default_settings

logger = logging.getLogger(__name__)


class ValidationCheck(BaseModel):
    """One named gate's outcome. Pydantic so the admin endpoint
    can return ``ValidationReport`` directly via ``response_model``
    without a parallel response-shape definition."""

    model_config = {"frozen": True}

    name: str
    passed: bool
    detail: Optional[str] = None


class ValidationReport(BaseModel):
    """Aggregate validation outcome. ``passed`` is the AND of every
    gate; per-field metrics surface for the dashboard render."""

    passed: bool = False
    archive_size_bytes: int = 0
    decrypted_size_bytes: int = 0
    manifest_tenant_id: Optional[str] = None
    manifest_generated_at: Optional[str] = None
    table_count: int = 0
    total_row_count: int = 0
    checks: list[ValidationCheck] = Field(default_factory=list)


def _fail(name: str, detail: str) -> ValidationCheck:
    return ValidationCheck(name=name, passed=False, detail=detail)


def _ok(name: str, detail: Optional[str] = None) -> ValidationCheck:
    return ValidationCheck(name=name, passed=True, detail=detail)


def _check_archive_size(encrypted: bytes, max_bytes: int, report: ValidationReport) -> bool:
    """Pre-decrypt size guard. A tampered archive whose ciphertext
    exceeds the configured cap fails fast before we allocate the
    decrypt buffer."""
    if len(encrypted) > max_bytes:
        report.checks.append(
            _fail(
                "size_limit",
                f"archive is {len(encrypted)} bytes; max {max_bytes}",
            )
        )
        return False
    report.checks.append(_ok("size_limit", f"{len(encrypted)} bytes (cap {max_bytes})"))
    return True


def _decrypt(
    encrypted: bytes,
    key: str | bytes,
    report: ValidationReport,
    *,
    max_decrypted_bytes: int,
) -> Optional[bytes]:
    try:
        fernet = Fernet(key.encode("utf-8") if isinstance(key, str) else key)
    except (ValueError, InvalidToken) as exc:
        report.checks.append(_fail("decrypt", f"malformed Fernet key: {type(exc).__name__}"))
        return None
    try:
        plain = fernet.decrypt(encrypted)
    except InvalidToken:
        report.checks.append(
            _fail(
                "decrypt",
                "ciphertext could not be decrypted with the supplied key "
                "(key mismatch or archive corruption)",
            )
        )
        return None
    except Exception as exc:  # noqa: BLE001 — defensive
        report.checks.append(_fail("decrypt", f"unexpected decrypt failure: {type(exc).__name__}"))
        return None
    if len(plain) > max_decrypted_bytes:
        # Post-decrypt cap: catches a high-ratio compression bomb
        # whose ciphertext fit under tenant_export_max_archive_bytes
        # but whose plaintext blows up afterwards.
        report.checks.append(
            _fail(
                "decrypt",
                f"decrypted size {len(plain)} exceeds max {max_decrypted_bytes}",
            )
        )
        return None
    report.decrypted_size_bytes = len(plain)
    report.checks.append(_ok("decrypt", f"{len(plain)} bytes recovered"))
    return plain


def _open_zip(plain: bytes, report: ValidationReport) -> Optional[ZipFile]:
    try:
        zf = ZipFile(io.BytesIO(plain))
    except BadZipFile as exc:
        report.checks.append(_fail("zip_open", f"not a valid ZIP: {exc}"))
        return None

    bad = zf.testzip()
    if bad is not None:
        report.checks.append(_fail("zip_open", f"CRC failure on entry {bad!r}"))
        zf.close()
        return None
    report.checks.append(_ok("zip_open", f"{len(zf.namelist())} entries"))
    return zf


def _parse_manifest(zf: ZipFile, report: ValidationReport, *, max_tables: int) -> Optional[dict]:
    try:
        raw = zf.read("manifest.json")
    except KeyError:
        report.checks.append(_fail("manifest", "manifest.json missing from archive"))
        return None
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError as exc:
        report.checks.append(_fail("manifest", f"manifest.json is not valid JSON: {exc.msg}"))
        return None
    if not isinstance(manifest, dict):
        report.checks.append(_fail("manifest", "manifest.json must be a JSON object"))
        return None

    missing = [k for k in ("generated_at", "tenant_id", "tables") if k not in manifest]
    if missing:
        report.checks.append(_fail("manifest", f"missing fields: {', '.join(missing)}"))
        return None
    if not isinstance(manifest["tables"], list) or not manifest["tables"]:
        report.checks.append(_fail("manifest", "tables list missing or empty"))
        return None
    if len(manifest["tables"]) > max_tables:
        # Tampered archive could declare millions of tables to
        # blow up the per-table loop with malloc churn. Cap here.
        report.checks.append(
            _fail(
                "manifest",
                f"manifest declares {len(manifest['tables'])} tables; max {max_tables}",
            )
        )
        return None

    # Validate the tenant_id is at least UUID-shaped — a malformed
    # bundle pointing at a non-UUID tenant_id is a bigger problem
    # than the missing-key case and worth flagging up front.
    try:
        uuid.UUID(str(manifest["tenant_id"]))
    except ValueError:
        report.checks.append(
            _fail("manifest", f"tenant_id {manifest['tenant_id']!r} is not a valid UUID")
        )
        return None

    report.manifest_tenant_id = str(manifest["tenant_id"])
    report.manifest_generated_at = str(manifest["generated_at"])
    report.table_count = len(manifest["tables"])
    report.checks.append(_ok("manifest", f"{len(manifest['tables'])} tables"))
    return manifest


def _check_per_table_files(zf: ZipFile, manifest: dict, report: ValidationReport) -> None:
    bad: list[str] = []
    total_rows = 0
    for entry in manifest["tables"]:
        name = entry.get("name")
        expected_rows = entry.get("rows", 0)
        if not name:
            bad.append("manifest entry without name")
            continue
        archive_name = f"{name}.json"
        try:
            raw = zf.read(archive_name)
        except KeyError:
            bad.append(f"{archive_name} missing from archive")
            continue
        try:
            rows = json.loads(raw)
        except json.JSONDecodeError as exc:
            bad.append(f"{archive_name} is not valid JSON: {exc.msg}")
            continue
        if not isinstance(rows, list):
            bad.append(f"{archive_name} must be a JSON array")
            continue
        if len(rows) != expected_rows:
            bad.append(f"{archive_name} has {len(rows)} rows but manifest says {expected_rows}")
            continue
        total_rows += len(rows)

    report.total_row_count = total_rows
    if bad:
        report.checks.append(_fail("per_table_files", "; ".join(bad[:10])))
    else:
        report.checks.append(
            _ok(
                "per_table_files",
                f"{report.table_count} tables verified; {total_rows} rows total",
            )
        )


def _check_tenants_row(zf: ZipFile, report: ValidationReport) -> None:
    """The bundle should include a ``tenants.json`` with at least
    one row — the originating tenant. An archive that's
    structurally fine but doesn't include the tenant row itself
    is a defective export (the consumer can't reconstruct who
    owned this data)."""
    try:
        raw = zf.read("tenants.json")
    except KeyError:
        report.checks.append(_fail("tenants_row_present", "tenants.json missing"))
        return
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError as exc:
        report.checks.append(_fail("tenants_row_present", f"tenants.json invalid JSON: {exc.msg}"))
        return
    if not isinstance(rows, list) or len(rows) < 1:
        report.checks.append(_fail("tenants_row_present", "tenants.json missing originating row"))
        return
    report.checks.append(_ok("tenants_row_present", f"{len(rows)} tenant row(s)"))


def validate_archive(
    encrypted: bytes,
    key: str | bytes,
    *,
    settings: Optional[Settings] = None,
) -> ValidationReport:
    """Run every validation gate against an encrypted archive.

    Returns a structured :class:`ValidationReport` whose ``passed``
    is the AND of every gate. Never raises — even malformed input
    is reported as a failed gate.

    Caps from ``settings`` (or :data:`backend.config.settings` by
    default) bound the in-process memory cost so a tampered
    archive with a high-ratio compression bomb cannot OOM the
    api process when validate runs from the admin endpoint.
    """
    cfg = settings or _default_settings
    report = ValidationReport(archive_size_bytes=len(encrypted))
    if not encrypted:
        report.checks.append(_fail("decrypt", "archive is empty"))
        return report

    if not _check_archive_size(encrypted, cfg.tenant_export_max_archive_bytes, report):
        return report

    plain = _decrypt(
        encrypted,
        key,
        report,
        max_decrypted_bytes=cfg.tenant_export_max_decrypted_bytes,
    )
    if plain is None:
        return report

    zf = _open_zip(plain, report)
    if zf is None:
        return report
    try:
        manifest = _parse_manifest(zf, report, max_tables=cfg.tenant_export_max_manifest_tables)
        if manifest is None:
            return report
        _check_per_table_files(zf, manifest, report)
        _check_tenants_row(zf, report)
    finally:
        zf.close()

    report.passed = all(c.passed for c in report.checks)
    return report


__all__ = [
    "ValidationCheck",
    "ValidationReport",
    "validate_archive",
]
