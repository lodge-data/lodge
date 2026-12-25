"""Unit tests for needs_processing() decision logic.

Mocks find_existing so the state machine is tested without a real DB.
The real DB integration is covered by the api-layer tests.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from backend.core.ingestion.tracker import needs_processing
from backend.models.documents.documents import Document

pytestmark = pytest.mark.unit


def _fake_doc(status: str, content_hash: str = "sha256-aaa") -> Document:
    return Document(
        title="fake",
        source_path="drive-id-1",
        mime_type="application/pdf",
        project_id=uuid.uuid4(),
        content_hash=content_hash,
        chunk_count=0,
        processing_status=status,
    )


class TestNeedsProcessing:
    def _call(self, existing, new_hash="sha256-aaa"):
        session = MagicMock()
        with patch("backend.core.ingestion.tracker.find_existing", return_value=existing):
            return needs_processing(
                session,
                source_path="drive-id-1",
                project_id=uuid.uuid4(),
                content_hash=new_hash,
            )

    def test_no_existing_document_needs_processing(self):
        needed, doc = self._call(None)
        assert needed is True
        assert doc is None

    def test_deleted_document_same_hash_is_brought_back(self):
        existing = _fake_doc("complete")
        existing.deleted_at = datetime.now(timezone.utc)
        needed, doc = self._call(existing)
        assert needed is True
        assert doc is existing

    def test_archived_document_same_hash_is_brought_back(self):
        existing = _fake_doc("complete")
        existing.archived_at = datetime.now(timezone.utc)
        needed, _doc = self._call(existing)
        assert needed is True

    def test_complete_same_hash_skipped(self):
        existing = _fake_doc(status="complete", content_hash="sha256-aaa")
        needed, doc = self._call(existing, new_hash="sha256-aaa")
        assert needed is False
        assert doc is existing

    def test_complete_different_hash_reprocessed(self):
        existing = _fake_doc(status="complete", content_hash="sha256-aaa")
        needed, doc = self._call(existing, new_hash="sha256-bbb")
        assert needed is True
        assert doc is existing

    def test_failed_always_retried(self):
        existing = _fake_doc(status="failed", content_hash="sha256-aaa")
        needed, _ = self._call(existing, new_hash="sha256-aaa")
        assert needed is True

    def test_pending_same_hash_reprocessed(self):
        """ "pending" means staged-but-never-finished: the deferred
        upload path persists the row + blob before the worker runs,
        and a crash mid-inline-ingest leaves the same state. The
        worker (or a same-bytes re-upload) must process it, not skip
        it as "content unchanged"."""
        existing = _fake_doc(status="pending", content_hash="sha256-aaa")
        needed, doc = self._call(existing, new_hash="sha256-aaa")
        assert needed is True
        assert doc is existing

    def test_pending_embedding_always_retried(self):
        existing = _fake_doc(status="pending_embedding", content_hash="sha256-aaa")
        needed, _ = self._call(existing, new_hash="sha256-aaa")
        assert needed is True

    def test_skipped_permanent_same_hash_stays_skipped(self):
        """Permanent skip applies to the exact rejected payload."""
        existing = _fake_doc(status="skipped_permanent", content_hash="sha256-aaa")
        needed, doc = self._call(existing, new_hash="sha256-aaa")
        assert needed is False
        assert doc is existing

    def test_skipped_permanent_different_hash_is_reprocessed(self):
        """Changed source bytes can repair rows from prior extractor bugs.

        Gmail exposed this: older syncs persisted thread-list JSON with no
        chunks, then later hydrated readable message text. The new text has
        a different hash and must not be trapped behind the old permanent
        skip state.
        """
        existing = _fake_doc(status="skipped_permanent", content_hash="sha256-aaa")
        needed, doc = self._call(existing, new_hash="sha256-bbb")
        assert needed is True
        assert doc is existing

    def test_not_processed_media_stays_not_processed(self):
        """MediaRegisterHandler writes processing_status='not_processed'. Those
        rows are media assets — they intentionally don't have text extraction
        and shouldn't be retried as if they'd failed. The current behavior
        depends on hash comparison in the non-failed/non-skipped branch."""
        existing = _fake_doc(status="not_processed", content_hash="sha256-aaa")
        needed, _ = self._call(existing, new_hash="sha256-aaa")
        # Matching hash → treated as unchanged.
        assert needed is False
