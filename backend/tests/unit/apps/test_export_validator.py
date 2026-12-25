"""Unit tests for the tenant export validator."""

from __future__ import annotations

import io
import json
import uuid
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from cryptography.fernet import Fernet

from backend.modules.tenants.export_validator import validate_archive

pytestmark = pytest.mark.unit


def _build_archive(
    *,
    key: bytes,
    tenant_id: str | None = None,
    tables: dict[str, list[dict]] | None = None,
    omit_manifest: bool = False,
    bad_manifest: bool = False,
    omit_tenants: bool = False,
    drop_table_file: str | None = None,
    truncate_bytes: int = 0,
) -> bytes:
    """Build a Fernet-encrypted, well-formed (or deliberately broken)
    tenant export archive. Each kwarg flips one specific failure
    mode for the test it's exercising."""
    tenant_id = tenant_id or str(uuid.uuid4())
    tables = (
        tables
        if tables is not None
        else {
            "tenants": [{"id": tenant_id, "name": "Test"}],
            "users": [{"id": str(uuid.uuid4())}],
        }
    )

    buf = io.BytesIO()
    with ZipFile(buf, mode="w", compression=ZIP_DEFLATED) as zf:
        if not omit_manifest:
            manifest = {
                "generated_at": "2026-05-02T10:00:00+00:00",
                "tenant_id": tenant_id,
                "tables": [
                    {"name": name, "rows": len(rows), "truncated": False}
                    for name, rows in tables.items()
                ],
            }
            if bad_manifest:
                # Write something that can't be parsed as JSON.
                zf.writestr("manifest.json", "{not json")
            else:
                zf.writestr("manifest.json", json.dumps(manifest))
        for name, rows in tables.items():
            if name == drop_table_file:
                continue
            if name == "tenants" and omit_tenants:
                continue
            zf.writestr(f"{name}.json", json.dumps(rows))

    plain = buf.getvalue()
    if truncate_bytes:
        plain = plain[:-truncate_bytes]
    return Fernet(key).encrypt(plain)


@pytest.fixture
def key() -> bytes:
    return Fernet.generate_key()


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


class TestHappyPath:
    def test_full_validation_passes(self, key: bytes) -> None:
        archive = _build_archive(key=key)
        report = validate_archive(archive, key)

        assert report.passed is True
        assert report.archive_size_bytes == len(archive)
        assert report.decrypted_size_bytes > 0
        assert report.manifest_tenant_id is not None
        assert report.table_count == 2
        assert report.total_row_count == 2
        names = {c.name for c in report.checks}
        assert {
            "size_limit",
            "decrypt",
            "zip_open",
            "manifest",
            "per_table_files",
            "tenants_row_present",
        } == names
        assert all(c.passed for c in report.checks)


# ---------------------------------------------------------------------------
# Decrypt gate
# ---------------------------------------------------------------------------


class TestDecryptGate:
    def test_wrong_key_fails_decrypt(self, key: bytes) -> None:
        archive = _build_archive(key=key)
        wrong_key = Fernet.generate_key()
        report = validate_archive(archive, wrong_key)
        assert report.passed is False
        decrypt_check = next(c for c in report.checks if c.name == "decrypt")
        assert decrypt_check.passed is False
        assert "key" in (decrypt_check.detail or "").lower()
        # No subsequent gate should have run after decrypt failed.
        # size_limit runs before decrypt, so it's the only other
        # gate present.
        assert {c.name for c in report.checks} == {"size_limit", "decrypt"}

    def test_malformed_key_fails_decrypt(self, key: bytes) -> None:
        archive = _build_archive(key=key)
        report = validate_archive(archive, "not-a-fernet-key")
        assert report.passed is False
        assert any(
            c.name == "decrypt" and "malformed" in (c.detail or "").lower() for c in report.checks
        )

    def test_empty_archive(self, key: bytes) -> None:
        report = validate_archive(b"", key)
        assert report.passed is False
        assert any(c.name == "decrypt" and not c.passed for c in report.checks)


# ---------------------------------------------------------------------------
# ZIP gate
# ---------------------------------------------------------------------------


class TestZipGate:
    def test_truncated_zip_fails(self, key: bytes) -> None:
        # Truncate the inner ZIP before encryption so decrypt
        # succeeds but ZipFile sees a broken archive.
        archive = _build_archive(key=key, truncate_bytes=200)
        report = validate_archive(archive, key)
        assert report.passed is False
        # Either zip_open fails (bad central directory) or
        # manifest fails (entry can't be read). Either is a
        # legitimate failure shape.
        assert any(
            c.name in {"zip_open", "manifest", "per_table_files"} and not c.passed
            for c in report.checks
        )

    def test_decrypted_non_zip_bytes(self, key: bytes) -> None:
        # Encrypt random bytes that aren't a ZIP.
        archive = Fernet(key).encrypt(b"plain text, not zip")
        report = validate_archive(archive, key)
        assert report.passed is False
        zip_check = next(c for c in report.checks if c.name == "zip_open")
        assert zip_check.passed is False


# ---------------------------------------------------------------------------
# Manifest gate
# ---------------------------------------------------------------------------


class TestManifestGate:
    def test_missing_manifest(self, key: bytes) -> None:
        archive = _build_archive(key=key, omit_manifest=True)
        report = validate_archive(archive, key)
        assert report.passed is False
        manifest_check = next(c for c in report.checks if c.name == "manifest")
        assert manifest_check.passed is False
        assert "missing" in (manifest_check.detail or "")

    def test_invalid_manifest_json(self, key: bytes) -> None:
        archive = _build_archive(key=key, bad_manifest=True)
        report = validate_archive(archive, key)
        assert report.passed is False
        assert any(c.name == "manifest" and "JSON" in (c.detail or "") for c in report.checks)

    def test_invalid_tenant_id_uuid(self, key: bytes) -> None:
        archive = _build_archive(key=key, tenant_id="not-a-uuid")
        report = validate_archive(archive, key)
        assert report.passed is False
        manifest_check = next(c for c in report.checks if c.name == "manifest")
        assert "UUID" in (manifest_check.detail or "")


# ---------------------------------------------------------------------------
# Per-table files gate
# ---------------------------------------------------------------------------


class TestPerTableFilesGate:
    def test_missing_table_file(self, key: bytes) -> None:
        # Manifest declares 'users' but the file is dropped.
        archive = _build_archive(key=key, drop_table_file="users")
        report = validate_archive(archive, key)
        assert report.passed is False
        per_table = next(c for c in report.checks if c.name == "per_table_files")
        assert per_table.passed is False
        assert "users.json" in (per_table.detail or "")

    def test_row_count_mismatch(self, key: bytes) -> None:
        # Build a manifest claiming 5 rows but write only 1.
        tenant_id = str(uuid.uuid4())
        buf = io.BytesIO()
        with ZipFile(buf, mode="w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "generated_at": "2026-05-02T10:00:00+00:00",
                        "tenant_id": tenant_id,
                        "tables": [
                            {"name": "tenants", "rows": 1, "truncated": False},
                            {"name": "users", "rows": 5, "truncated": False},
                        ],
                    }
                ),
            )
            zf.writestr("tenants.json", json.dumps([{"id": tenant_id}]))
            zf.writestr("users.json", json.dumps([{"id": str(uuid.uuid4())}]))
        encrypted = Fernet(key).encrypt(buf.getvalue())
        report = validate_archive(encrypted, key)
        assert report.passed is False
        per_table = next(c for c in report.checks if c.name == "per_table_files")
        assert "rows" in (per_table.detail or "")


# ---------------------------------------------------------------------------
# Tenants row gate
# ---------------------------------------------------------------------------


class TestTenantsRowGate:
    def test_tenants_file_missing(self, key: bytes) -> None:
        # Tables don't include 'tenants' at all.
        archive = _build_archive(
            key=key,
            tables={"users": [{"id": str(uuid.uuid4())}]},
        )
        report = validate_archive(archive, key)
        assert report.passed is False
        check = next(c for c in report.checks if c.name == "tenants_row_present")
        assert check.passed is False

    def test_tenants_file_empty(self, key: bytes) -> None:
        archive = _build_archive(
            key=key,
            tables={"tenants": []},
        )
        report = validate_archive(archive, key)
        assert report.passed is False
        check = next(c for c in report.checks if c.name == "tenants_row_present")
        assert check.passed is False


# ---------------------------------------------------------------------------
# Size caps — DoS hardening for tampered archives
# ---------------------------------------------------------------------------


class TestSizeCaps:
    def test_oversized_archive_fails_size_limit(self, key: bytes) -> None:
        # Build a small valid archive then run with a tiny cap so
        # the size_limit gate trips before decrypt.
        from backend.config import Settings

        archive = _build_archive(key=key)
        cfg = Settings(
            secret_key="x" * 32,
            tenant_export_max_archive_bytes=10,
        )
        report = validate_archive(archive, key, settings=cfg)
        assert report.passed is False
        # No decrypt gate runs — size_limit fails first.
        names = [c.name for c in report.checks]
        assert names == ["size_limit"]
        assert report.checks[0].passed is False

    def test_oversized_decrypted_fails_decrypt(self, key: bytes) -> None:
        from backend.config import Settings

        archive = _build_archive(key=key)
        # Allow the encrypted size but cap plaintext below it so
        # decrypt's post-check trips.
        cfg = Settings(
            secret_key="x" * 32,
            tenant_export_max_archive_bytes=10_000_000,
            tenant_export_max_decrypted_bytes=10,
        )
        report = validate_archive(archive, key, settings=cfg)
        assert report.passed is False
        decrypt_check = next(c for c in report.checks if c.name == "decrypt")
        assert decrypt_check.passed is False
        assert "exceeds max" in (decrypt_check.detail or "")

    def test_too_many_tables_fails_manifest(self, key: bytes) -> None:
        # Build a manifest with more tables than the cap allows.
        from backend.config import Settings

        many = {f"table_{i}": [{"id": i}] for i in range(20)}
        many["tenants"] = [{"id": str(uuid.uuid4())}]
        archive = _build_archive(key=key, tables=many)
        cfg = Settings(
            secret_key="x" * 32,
            tenant_export_max_archive_bytes=10_000_000,
            tenant_export_max_decrypted_bytes=10_000_000,
            tenant_export_max_manifest_tables=5,
        )
        report = validate_archive(archive, key, settings=cfg)
        assert report.passed is False
        manifest_check = next(c for c in report.checks if c.name == "manifest")
        assert "max 5" in (manifest_check.detail or "")

    def test_default_cap_admits_every_exportable_table(self) -> None:
        # A default below the exporter's table count fails every real export.
        from backend.config import Settings
        from backend.models.registry import register_models
        from backend.modules.tenants.lifecycle import exportable_table_names

        register_models()
        cap = Settings(secret_key="x" * 32).tenant_export_max_manifest_tables
        assert cap >= len(exportable_table_names())
