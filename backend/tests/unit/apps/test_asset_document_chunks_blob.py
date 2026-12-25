from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

import backend.modules.object_storage.factory as factory_mod
from backend.models.documents.consents import DocumentConsent
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.document_chunks import (
    DocumentChunksError,
    materialize_document_chunks,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.unit.apps.asset_document_chunks_test_helpers import (
    ensure_document_chunks_registered,  # noqa: F401 - imported so pytest registers autouse fixture.
    make_context,
    make_doc,
    seed_chunks,
)

pytestmark = pytest.mark.unit


class TestFromBlobPath:
    """When ``Document.original_blob_key`` points at a real backend
    object, the @asset reads those bytes back and feeds them
    through the chunker — the architectural completion of the
    asset-graph migration. Legacy rows (NULL blob_key) keep working
    via the join+rechunk fallback."""

    def test_blob_path_used_when_key_set(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Pin the source-path branch: a doc with a populated
        ``original_blob_key`` and bytes available in the configured
        backend goes through the from-blob path. The result dict
        includes ``source: from_blob`` so the admin UI can surface
        which path ran."""
        backend = LocalFilesystemBackend(tmp_path)
        original_bytes = (
            "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
            "Sed do eiusmod tempor incididunt ut labore et dolore magna "
            "aliqua. Ut enim ad minim veniam, quis nostrud exercitation."
        ).encode("utf-8")

        doc = make_doc(db_session, project)
        # Use the production-shape key so the regex shape guard
        # accepts it: documents/<project_uuid>/<document_uuid>.bin
        blob_key = f"documents/{project.id}/{doc.id}.bin"
        backend.put(blob_key, original_bytes)
        doc.original_blob_key = blob_key
        doc.mime_type = "text/plain"
        db_session.add(doc)
        db_session.commit()

        monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)

        # Seed two stale chunks — the from-blob path should
        # discard them.
        seed_chunks(db_session, doc, ["stale-existing-1", "stale-existing-2"])

        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()

        assert result["source"] == "from_blob"
        assert result["chunk_count"] >= 1

    def test_tampered_blob_key_rejected_falls_back_to_join_path(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A row whose ``original_blob_key`` doesn't match the
        production shape (e.g., ``../../secrets/env`` from a
        manual SQL touch) MUST be rejected before reaching
        ``backend.get()``. Pin the regex guard — defense-in-depth
        against schema tamper at the @asset boundary."""
        backend = LocalFilesystemBackend(tmp_path)

        def _spy_get(key):
            raise AssertionError("tampered blob_key should be rejected before backend.get")

        monkeypatch.setattr(backend, "get", _spy_get)
        monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)

        doc = make_doc(db_session, project)
        doc.original_blob_key = "../../secrets/env"
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
            ],
        )
        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()
        # Asset fell back to join path; backend.get was never called.
        assert result["source"] == "from_existing_chunks"

    def test_consent_revoked_blocks_rematerialize(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Consent gate at the worker layer: a document
        whose subject withdrew consent must NOT be rematerialized
        even by an admin trigger. Same gate the imperative API
        read paths apply (api/documents/)."""
        doc = make_doc(db_session, project)
        seed_chunks(
            db_session,
            doc,
            ["chunk content long enough to clear the 80-char floor for sure."],
        )
        now = datetime.now(timezone.utc)
        consent = DocumentConsent(
            document_id=doc.id,
            subject_identifier="test-subject",
            basis="explicit",
            granted_at=now,
            revoked_at=now,
            revocation_reason="test",
        )
        db_session.add(consent)
        db_session.commit()

        ctx = make_context(db_session, partition_key=str(doc.id))
        with pytest.raises(DocumentChunksError) as exc_info:
            materialize_document_chunks(context=ctx)
        assert "consent" in str(exc_info.value).lower()

    def test_legacy_doc_falls_back_to_join_path(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Documents with NULL ``original_blob_key`` (legacy, ingested
        before document-blob persistence) keep working via the join+rechunk path.
        Result dict reports ``source: from_existing_chunks`` so
        ops can spot legacy rows in the admin run results."""
        # Ensure the factory raises if accidentally called — proves
        # the legacy path doesn't try to fetch a blob.
        def _no_factory():
            raise AssertionError("legacy path must not call get_object_storage")

        monkeypatch.setattr(factory_mod, "get_object_storage", _no_factory)

        doc = make_doc(db_session, project)
        # original_blob_key stays NULL (default).
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
            ],
        )

        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()

        assert result["source"] == "from_existing_chunks"
        assert result["chunk_count"] >= 1

    def test_orphan_blob_pointer_falls_back_to_join_path(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A row whose ``original_blob_key`` references a missing
        backend object (manual cleanup, race condition) falls back
        to the join+rechunk path rather than raising. Critical for
        operational resilience: orphan pointers must not break
        rematerialize."""
        backend = LocalFilesystemBackend(tmp_path)
        # Don't put any object — the key will be missing.
        monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)

        doc = make_doc(db_session, project)
        doc.original_blob_key = "documents/never-existed.bin"
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
            ],
        )

        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()
        assert result["source"] == "from_existing_chunks"

    def test_backend_construction_failure_falls_back_to_join_path(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If ``get_object_storage`` itself raises (S3 misconfigured,
        boto3 missing, broken local-fs root), the asset doesn't
        crash on docs that happen to have ``original_blob_key``
        set — it falls back to join+rechunk. Critical for
        operator-recovery scenarios where the backend is
        temporarily broken but the chunker config still needs
        rematerialize."""
        def _broken_factory():
            raise RuntimeError("simulated backend construction failure")

        monkeypatch.setattr(factory_mod, "get_object_storage", _broken_factory)

        doc = make_doc(db_session, project)
        doc.original_blob_key = "documents/probe.bin"
        seed_chunks(
            db_session,
            doc,
            [
                "Lorem ipsum dolor sit amet, consectetur adipiscing elit. "
                "Sed do eiusmod tempor incididunt ut labore et dolore.",
            ],
        )

        ctx = make_context(db_session, partition_key=str(doc.id))
        result = materialize_document_chunks(context=ctx)
        db_session.commit()
        assert result["source"] == "from_existing_chunks"
