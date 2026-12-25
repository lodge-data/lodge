from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.modules.asset_graph import get_asset
from backend.modules.asset_graph.assets.document_chunks import (
    DOCUMENTS_PARTITION_SPEC,
    DocumentChunksError,
    materialize_document_chunks,
)
from backend.tests.unit.apps.asset_document_chunks_test_helpers import (
    ensure_document_chunks_registered,  # noqa: F401 - imported so pytest registers autouse fixture.
    make_context,
)

pytestmark = pytest.mark.unit


class TestRegistration:
    def test_asset_registered_with_correct_metadata(self) -> None:
        """The @asset decorator runs at module import; the registry
        should know about document.chunks with the documents
        partition spec."""
        defn = get_asset("document.chunks")
        assert defn.key == "document.chunks"
        # Equality, not identity — frozen dataclass equality is
        # by value, so a re-registration in the autouse fixture
        # produces an equal but distinct instance. ``is`` would
        # accidentally pass under module-import-only and fail
        # after a fixture re-register.
        assert defn.partitions == DOCUMENTS_PARTITION_SPEC
        assert defn.group == "ingestion"


class TestMissingInputs:
    def test_missing_partition_key_raises(self, db_session: Session) -> None:
        ctx = make_context(db_session, partition_key=None)
        with pytest.raises(DocumentChunksError):
            materialize_document_chunks(context=ctx)

    def test_invalid_partition_key_raises(self, db_session: Session) -> None:
        ctx = make_context(db_session, partition_key="not-a-uuid")
        with pytest.raises(DocumentChunksError):
            materialize_document_chunks(context=ctx)

    def test_missing_document_raises(self, db_session: Session) -> None:
        ctx = make_context(db_session, partition_key=str(uuid.uuid4()))
        with pytest.raises(DocumentChunksError):
            materialize_document_chunks(context=ctx)
