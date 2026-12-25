"""Fail-closed scanner protocol and the real parsing/persistence entry points."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.config import settings
from backend.core.security import malware

pytestmark = pytest.mark.contract


@pytest.fixture
def scanner(monkeypatch):
    monkeypatch.setattr(settings, "malware_scan_required", True)
    monkeypatch.setattr(settings, "malware_scan_url", "https://scanner.example/scan")
    monkeypatch.setattr(settings, "malware_scan_token", "test-only-" * 5)
    connection = Mock()
    monkeypatch.setattr(malware.http.client, "HTTPSConnection", Mock(return_value=connection))
    return connection


def response(scanner, status=200, body=None):
    scanner.getresponse.return_value = SimpleNamespace(
        status=status, read=lambda _: json.dumps(body).encode()
    )


def test_clean_stream_is_hashed_and_rewound(scanner):
    data = b"ordinary document"
    digest = hashlib.sha256(data).hexdigest()
    response(scanner, body={"status": "clean", "sha256": digest})
    source = io.BytesIO(b"prefix" + data)
    source.seek(6)
    assert malware.scan_stream(source, len(data)) == digest
    assert source.tell() == 6
    assert b"".join(call.args[0] for call in scanner.send.call_args_list) == data
    scanner.close.assert_called_once()


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (422, {}, malware.MalwareDetectedError),
        (413, {}, malware.MalwareScanLimitError),
        (503, {}, malware.MalwareScanError),
        (302, {}, malware.MalwareScanError),
        (200, {"status": "clean", "sha256": "wrong"}, malware.MalwareScanError),
        (200, {"status": "blocked"}, malware.MalwareScanError),
    ],
)
def test_refused_or_unverified_scan_never_passes(scanner, status, body, error):
    response(scanner, status, body)
    with pytest.raises(error):
        malware.scan_bytes(b"data")


def test_incomplete_stream_restores_offset(scanner):
    source = io.BytesIO(b"short")
    with pytest.raises(malware.MalwareScanError, match="ended"):
        malware.scan_stream(source, 20)
    assert source.tell() == 0
    scanner.getresponse.assert_not_called()


def test_network_failure_blocks(scanner):
    scanner.endheaders.side_effect = OSError("connection failed")
    with pytest.raises(malware.MalwareScanError, match="unavailable"):
        malware.scan_bytes(b"data")


def test_insecure_configuration_blocks(scanner, monkeypatch):
    monkeypatch.setattr(settings, "malware_scan_url", "http://scanner.example/scan")
    with pytest.raises(malware.MalwareScanError, match="not configured"):
        malware.scan_bytes(b"data")


@pytest.mark.parametrize(
    "entry", ["document", "table", "source", "file", "stream", "file_revision", "docx_revision"]
)
@pytest.mark.parametrize(
    "error", [malware.MalwareDetectedError, malware.MalwareScanError, malware.MalwareScanLimitError]
)
def test_real_entry_points_block_before_parsing_or_persistence(monkeypatch, entry, error):
    from backend.core.files import persistence
    from backend.core.ingestion import source_blobs, structured_tables, unstructured_pipeline

    def refuse(*_args):
        raise error("test scanner refusal")

    monkeypatch.setattr(malware, "scan_bytes", refuse)
    monkeypatch.setattr(malware, "scan_stream", refuse)
    session = Mock()
    storage = Mock()
    project_id = uuid.uuid4()
    common = dict(
        session=session,
        project_id=project_id,
        tenant_id=None,
        created_by=None,
        filename="sample.txt",
        content_type="text/plain",
        object_storage=storage,
    )
    with pytest.raises(error, match="test scanner refusal"):
        if entry == "document":
            unstructured_pipeline.partition_document(b"data", "text/plain", "sample.txt")
        elif entry == "table":
            structured_tables.parse_file_tables(b"a,b\n1,2\n", "sample.csv")
        elif entry == "source":
            source_blobs.persist_source_blob(
                session=session,
                document_id=uuid.uuid4(),
                project_id=project_id,
                data=b"data",
                mime_type="text/plain",
                object_storage=storage,
            )
        elif entry == "file":
            persistence.create_file_asset(data=b"data", **common)
        elif entry == "stream":
            persistence.create_verified_stream_file_asset(
                source=io.BytesIO(b"data"),
                size_bytes=4,
                content_hash=hashlib.sha256(b"data").hexdigest(),
                **common,
            )
        elif entry == "file_revision":
            from backend.core.agent.generated_file_revision import revise_generated_file_asset

            revise_generated_file_asset(
                session=session,
                file_asset=Mock(),
                attached=Mock(),
                conversation_id=uuid.uuid4(),
                project_id=project_id,
                tenant_id=None,
                actor_id=uuid.uuid4(),
                content=b"data",
                content_type="text/plain",
            )
        else:
            from backend.core.wopi.blob_revisions import persist_new_docx_revision

            persist_new_docx_revision(
                session,
                Mock(),
                new_bytes=b"data",
                label="revision",
                actor_id=None,
            )
    assert session.mock_calls == []
    assert storage.mock_calls == []


def test_clean_table_still_parses(scanner):
    from backend.core.ingestion.structured_tables import parse_file_tables

    data = b"name,value\nexample,42\n"
    response(scanner, body={"status": "clean", "sha256": hashlib.sha256(data).hexdigest()})
    tables = parse_file_tables(data, "sample.csv")
    assert tables[0].dataframe.to_dict("records") == [{"name": "example", "value": 42}]


def test_file_persistence_rejects_a_fabricated_cloud_receipt(
    db_session, project, admin_user, monkeypatch
):
    from backend.core.files import create_verified_stream_file_asset
    from backend.core.security import azure_malware
    from backend.core.security.azure_malware import CleanScan, PendingScan
    from backend.models.base import utcnow

    data = b"file"
    digest = hashlib.sha256(data).hexdigest()
    forged = CleanScan(
        PendingScan(f"scans/{uuid.uuid4()}", '"version"', digest, len(data), utcnow().isoformat()),
        utcnow().isoformat(),
        object(),
    )

    def persist(receipt):
        return create_verified_stream_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=admin_user.id,
            source=io.BytesIO(data),
            size_bytes=len(data),
            content_hash=digest,
            filename="file.txt",
            content_type="text/plain",
            metadata={},
            clean_scan=receipt,
        )

    with pytest.raises(ValueError, match="scanner receipt"):
        persist(forged)
    blob = SimpleNamespace(
        get_blob_tags=lambda: {"Malware Scanning scan result": "No threats found"},
        get_blob_properties=lambda: SimpleNamespace(etag='"version"', size=len(data)),
    )
    monkeypatch.setattr(azure_malware, "_quarantine_blob", lambda name: (Mock(), blob))
    verified = azure_malware.check_scan(forged.pending)
    assert persist(verified).content_hash == digest
