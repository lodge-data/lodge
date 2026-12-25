"""HTTP-level tests for ``POST /projects/{project_id}/files/{file_id}/promote``.

Pins the operator file-promotion contract:
- document-category files (docx/pdf/txt/md/...) run through the shared
  ``IngestionPipeline.process_file`` path and land as a Document with
  source blob + chunks;
- spreadsheet-category files (xlsx/csv) run through the shared
  ``parse_file_tables`` + ``create_table_from_dataframe`` path and land
  as one DataTable per worksheet (xlsx) or one DataTable (csv);
- every promotion records an operator-attributed lineage edge from the
  source File asset;
- re-promotion is idempotent (``status="existing"``, same asset ids);
- unsupported types, blob-less files, cross-project ids, and
  non-member callers are rejected.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.files import create_file_asset, create_registered_file_asset
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.tables.ingestion.replace import replace_target
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.project_branches.branches import record_branch_change

pytestmark = pytest.mark.integration

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

# Long enough to clear the structured partitioner's quality floor.
_DOC_BODY = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do "
    "eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut "
    "enim ad minim veniam, quis nostrud exercitation ullamco laboris "
    "nisi ut aliquip ex ea commodo consequat duis aute irure dolor."
)


_BACKFILL = (
    Path(__file__).resolve().parents[3]
    / "migrations"
    / "sql"
    / "0931_promoted_tables_are_uploads.sql"
)


class _FakeEmbedder(EmbeddingProvider):
    def dimension(self) -> int:
        return 4

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t)) for _ in range(4)] for t in texts]

    async def embed_query(self, query: str) -> list[float]:
        return [float(len(query)) for _ in range(4)]

    def supports_batch(self) -> bool:
        return False


class _FakeVectorStore(VectorStore):
    def __init__(self) -> None:
        self.records: dict[str, VectorRecord] = {}

    async def upsert(self, records: list[VectorRecord]) -> int:
        for record in records:
            self.records[record.id] = record
        return len(records)

    async def search(self, query_vector, top_k=10, filter_metadata=None):
        return []

    async def delete(self, ids: list[str]) -> int:
        removed = 0
        for vector_id in ids:
            if self.records.pop(vector_id, None) is not None:
                removed += 1
        return removed

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        return 0

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None


@pytest.fixture
def ingestion_pipeline(session_factory, monkeypatch: pytest.MonkeyPatch):
    """Install a real IngestionPipeline (fake embedder/vectors, real
    object storage + partitioner) as the process-global upload pipeline
    so the documents promotion branch exercises the same machinery as
    ``POST /documents/upload``."""
    from backend.core.ingestion import pipeline_registry

    pipeline = IngestionPipeline(
        embedder=_FakeEmbedder(),
        vectors=_FakeVectorStore(),
        session_factory=session_factory,
        object_storage=get_object_storage(),
    )
    monkeypatch.setattr(pipeline_registry, "_pipeline", pipeline)
    return pipeline


def _seed_file(
    session: Session,
    project: Project,
    user: User,
    *,
    data: bytes,
    filename: str,
    content_type: str,
) -> FileAsset:
    file_asset = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=user.id,
        data=data,
        filename=filename,
        content_type=content_type,
        name=filename,
    )
    session.commit()
    session.refresh(file_asset)
    return file_asset


def _docx_bytes() -> bytes:
    from docx import Document as DocxDocument

    buffer = io.BytesIO()
    document = DocxDocument()
    document.add_heading("Promotion fixture report", level=1)
    document.add_paragraph(_DOC_BODY)
    document.add_paragraph(_DOC_BODY)
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    alpha = workbook.active
    alpha.title = "Alpha"
    alpha.append(["name", "score"])
    alpha.append(["ada", 1])
    alpha.append(["grace", 2])
    beta = workbook.create_sheet("Beta")
    beta.append(["city", "population"])
    beta.append(["springfield", 30700])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _promotion_edges(
    session: Session,
    file_id: uuid.UUID,
    downstream_kind: AssetKind,
) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge).where(
                AssetEdge.upstream_kind == AssetKind.FILE.value,
                AssetEdge.upstream_id == file_id,
                AssetEdge.downstream_kind == downstream_kind.value,
            )
        ).all()
    )


def _promote(client: TestClient, project_id: uuid.UUID, file_id: uuid.UUID):
    return client.post(f"/api/projects/{project_id}/files/{file_id}/promote")


class TestFileUpload:
    def test_pptx_upload_stores_generic_file_without_document_ingestion(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        data = b"PK\x03\x04pptx-like opaque attachment bytes"

        response = admin_client.post(
            f"/api/projects/{project.id}/files/upload",
            files={
                "file": (
                    "lodge-pitch-deck-landing.pptx",
                    data,
                    PPTX_MIME,
                )
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["filename"] == "lodge-pitch-deck-landing.pptx"
        assert body["name"] == "lodge-pitch-deck-landing.pptx"
        assert body["content_type"] == PPTX_MIME
        assert body["size_bytes"] == len(data)
        assert body["project_id"] == str(project.id)
        assert body["has_blob"] is True

        file_id = uuid.UUID(body["id"])
        db_session.expire_all()
        file_asset = db_session.get(FileAsset, file_id)
        assert file_asset is not None
        assert file_asset.created_by == admin_user.id
        assert file_asset.extra_metadata == {"source": "project_file_upload"}
        assert get_object_storage().get(file_asset.blob_key) == data

        documents = db_session.exec(
            select(Document).where(Document.source_path == "lodge-pitch-deck-landing.pptx")
        ).all()
        assert documents == []

    def test_file_upload_rejects_empty_blob(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        response = admin_client.post(
            f"/api/projects/{project.id}/files/upload",
            files={"file": ("empty.bin", b"", "application/octet-stream")},
        )

        assert response.status_code == 400
        assert response.json()["detail"] == "Uploaded file is empty"


class TestDocumentPromotion:
    def test_docx_promotes_to_document_with_chunks_and_lineage(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        ingestion_pipeline,
    ) -> None:
        data = _docx_bytes()
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=data,
            filename="quarterly-report.docx",
            content_type=DOCX_MIME,
        )

        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["target_kind"] == "document"
        assert body["status"] == "created"
        assert len(body["assets"]) == 1
        asset = body["assets"][0]
        assert asset["kind"] == "document"
        assert asset["ingest_status"] == "complete"
        assert asset["chunk_count"] >= 1

        document_id = uuid.UUID(asset["id"])
        db_session.expire_all()
        document = db_session.get(Document, document_id)
        assert document is not None
        assert document.project_id == project.id
        assert document.source_path == f"file-promotion:{file_asset.id}.docx"
        # Full ingestion: original blob staged + chunks persisted.
        assert document.original_blob_key
        assert get_object_storage().get(document.original_blob_key) == data
        chunks = db_session.exec(
            select(DocumentChunk).where(DocumentChunk.document_id == document_id)
        ).all()
        assert len(chunks) >= 1

        edges = _promotion_edges(db_session, file_asset.id, AssetKind.DOCUMENT)
        assert len(edges) == 1
        edge = edges[0]
        assert edge.downstream_id == document_id
        assert edge.edge_type == "derived_from"
        assert edge.emitter_kind == EMITTER_KIND_USER_DIRECT
        assert edge.created_by == admin_user.id
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["kind"] == "file_promotion"
        assert edge.edge_metadata["emitter_tool_name"] == "file_promotion"

    def test_docx_repromotion_returns_existing_document(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        ingestion_pipeline,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=_docx_bytes(),
            filename="repromote.docx",
            content_type=DOCX_MIME,
        )

        first = _promote(admin_client, project.id, file_asset.id)
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "created"
        document_id = first.json()["assets"][0]["id"]

        second = _promote(admin_client, project.id, file_asset.id)
        assert second.status_code == 200, second.text
        assert second.json()["status"] == "existing"
        assert second.json()["assets"][0]["id"] == document_id

        db_session.expire_all()
        edges = _promotion_edges(db_session, file_asset.id, AssetKind.DOCUMENT)
        assert len(edges) == 1  # re-emission deduped

    def test_document_promotion_503_when_pipeline_not_configured(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.core.ingestion import pipeline_registry

        monkeypatch.setattr(pipeline_registry, "_pipeline", None)
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"plain text promotion body, long enough to be a real note.",
            filename="notes.txt",
            content_type="text/plain",
        )
        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 503
        assert response.json()["detail"] == "Ingestion pipeline not initialized"


class TestDataTablePromotion:
    def test_csv_promotes_to_single_datatable(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        data = b"name,score\nada,1\ngrace,2\n"
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=data,
            filename="scores.csv",
            content_type="text/csv",
        )

        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["target_kind"] == "datatable"
        assert body["status"] == "created"
        assert len(body["assets"]) == 1
        asset = body["assets"][0]
        assert asset["kind"] == "datatable"
        assert asset["row_count"] == 2
        assert asset["sheet_name"] is None

        table_id = uuid.UUID(asset["id"])
        db_session.expire_all()
        table = db_session.get(DataTable, table_id)
        assert table is not None
        assert table.project_id == project.id
        assert table.row_count == 2
        # Single-table files reuse the raw byte hash so promotion
        # dedups against manual /tables/upload of the same bytes.
        assert table.content_hash == sha256(data).hexdigest()

        edges = _promotion_edges(db_session, file_asset.id, AssetKind.DATATABLE)
        assert len(edges) == 1
        edge = edges[0]
        assert edge.downstream_id == table_id
        assert edge.edge_type == "produces"
        assert edge.emitter_kind == EMITTER_KIND_USER_DIRECT
        assert edge.created_by == admin_user.id
        assert edge.downstream_locator == {"table_index": 0}
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["kind"] == "structured_table_extraction"
        assert edge.edge_metadata["source"] == "file_promotion"

    def test_a_promoted_table_takes_a_newer_upload_as_its_next_version(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"item,on_hand\nA-1,4\n",
            filename="item-master.csv",
            content_type="text/csv",
        )

        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 200, response.text
        table_id = uuid.UUID(response.json()["assets"][0]["id"])

        db_session.expire_all()
        table = db_session.get(DataTable, table_id)
        assert table is not None
        # A person uploaded the file, so the next day's export replaces its rows.
        assert table.producer_kind == UPLOAD_PRODUCER_KIND
        assert (
            replace_target(db_session, datatable_id=table_id, project_id=project.id).id == table_id
        )

    def test_tables_promoted_before_the_stamp_are_marked_as_uploads(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"item,on_hand\nA-1,4\n",
            filename="item-master.csv",
            content_type="text/csv",
        )
        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 200, response.text
        promoted_id = uuid.UUID(response.json()["assets"][0]["id"])

        # A branch working copy of the promoted table, and a table no file made.
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"backfill-{uuid.uuid4().hex[:8]}",
            clock_at=datetime.now(timezone.utc),
        )
        db_session.add(branch)
        db_session.commit()
        other = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="forecast output",
            pg_table_name=f"dt_backfill_{uuid.uuid4().hex[:12]}",
        )
        db_session.add(other)
        db_session.flush()
        with tenant_scope(project.tenant_id), project_branch_scope(branch.id):
            copy = DataTable(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                display_name="item-master.csv",
                pg_table_name=f"dt_backfill_{uuid.uuid4().hex[:12]}",
            )
            db_session.add(copy)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="datatable",
                resource_id=copy.id,
                logical_resource_id=promoted_id,
                display_name=copy.display_name,
                change_type="updated",
            )
            copy_id = copy.id
            db_session.commit()
        other_id = other.id
        # Promotion stamped no producer before this fix.
        db_session.execute(
            text("UPDATE data_tables SET producer_kind = NULL WHERE id = ANY(:ids)"),
            {"ids": [promoted_id, copy_id]},
        )
        db_session.commit()

        db_session.execute(text(_BACKFILL.read_text()))
        db_session.commit()
        producers = dict(
            db_session.execute(
                text("SELECT id, producer_kind FROM data_tables WHERE id = ANY(:ids)"),
                {"ids": [promoted_id, copy_id, other_id]},
            ).all()
        )
        assert producers == {
            promoted_id: UPLOAD_PRODUCER_KIND,
            copy_id: UPLOAD_PRODUCER_KIND,
            other_id: None,
        }

    def test_csv_repromotion_returns_existing_table(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"a,b\n1,2\n",
            filename="dedupe.csv",
            content_type="text/csv",
        )

        first = _promote(admin_client, project.id, file_asset.id)
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "created"
        table_id = first.json()["assets"][0]["id"]

        second = _promote(admin_client, project.id, file_asset.id)
        assert second.status_code == 200, second.text
        assert second.json()["status"] == "existing"
        assert second.json()["assets"][0]["id"] == table_id

        db_session.expire_all()
        edges = _promotion_edges(db_session, file_asset.id, AssetKind.DATATABLE)
        assert len(edges) == 1

    def test_xlsx_promotes_one_datatable_per_sheet(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=_xlsx_bytes(),
            filename="metrics.xlsx",
            content_type=XLSX_MIME,
        )

        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["target_kind"] == "datatable"
        assert body["status"] == "created"
        assert len(body["assets"]) == 2
        by_sheet = {asset["sheet_name"]: asset for asset in body["assets"]}
        assert set(by_sheet) == {"Alpha", "Beta"}
        assert by_sheet["Alpha"]["row_count"] == 2
        assert by_sheet["Beta"]["row_count"] == 1
        assert by_sheet["Alpha"]["id"] != by_sheet["Beta"]["id"]

        db_session.expire_all()
        tables = [db_session.get(DataTable, uuid.UUID(asset["id"])) for asset in body["assets"]]
        assert all(table is not None for table in tables)
        # Per-sheet content hashes stay distinct so the live-rows
        # unique index dedups each sheet independently.
        hashes = {table.content_hash for table in tables}
        assert len(hashes) == 2

        edges = _promotion_edges(db_session, file_asset.id, AssetKind.DATATABLE)
        assert len(edges) == 2
        assert {edge.edge_metadata["sheet_name"] for edge in edges} == {
            "Alpha",
            "Beta",
        }

        # Idempotent re-promotion returns the same two tables.
        second = _promote(admin_client, project.id, file_asset.id)
        assert second.status_code == 200, second.text
        assert second.json()["status"] == "existing"
        assert {asset["id"] for asset in second.json()["assets"]} == {
            asset["id"] for asset in body["assets"]
        }


class TestPromotionRejections:
    def test_unsupported_type_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"\x89PNG\r\n\x1a\nfake-image-bytes",
            filename="photo.png",
            content_type="image/png",
        )
        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 415
        assert response.json()["detail"] == "File type cannot be promoted"

    def test_cross_project_file_id_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="Other Project",
            description="pytest fixture",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.commit()
        file_asset = _seed_file(
            db_session,
            other_project,
            admin_user,
            data=b"a,b\n1,2\n",
            filename="elsewhere.csv",
            content_type="text/csv",
        )
        # File belongs to other_project; addressing it through
        # `project` must 404 without creating anything.
        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 404
        db_session.expire_all()
        assert _promotion_edges(db_session, file_asset.id, AssetKind.DATATABLE) == []

    def test_non_member_rejected(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = _seed_file(
            db_session,
            project,
            admin_user,
            data=b"a,b\n1,2\n",
            filename="private.csv",
            content_type="text/csv",
        )
        response = _promote(user_client, project.id, file_asset.id)
        assert response.status_code == 404

    def test_registered_file_without_blob_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        file_asset = create_registered_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=admin_user.id,
            filename="registered-only.csv",
            content_type="text/csv",
            size_bytes=128,
        )
        db_session.commit()
        response = _promote(admin_client, project.id, file_asset.id)
        assert response.status_code == 409
        assert response.json()["detail"] == "File has no stored bytes to promote"
