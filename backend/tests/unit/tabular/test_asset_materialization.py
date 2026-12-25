"""Tests for asset_materializations + record_materialization / latest_materialization."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.assets.materializations import AssetMaterialization
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization, record_edge, record_materialization
from backend.modules.lineage.service import (
    MAX_MATERIALIZATION_METADATA_BYTES,
    MaterializationBlockedByQualityError,
    MaterializationMetadataTooLargeError,
)

pytestmark = pytest.mark.unit


def _seed_run(session: Session, project: Project) -> PipelineRun:
    run = PipelineRun(
        id=uuid.uuid4(),
        project_id=project.id,
        pipeline_type="ingest",
        status="succeeded",
    )
    session.add(run)
    session.flush()
    return run


def _seed_document(session: Session, project: Project, title: str = "Document") -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


def _seed_entity(session: Session, project: Project, name: str = "Entity") -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _seed_table(session: Session, project: Project, name: str = "Table") -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"asset_materialization_{uuid.uuid4().hex}",
    )
    session.add(table)
    session.flush()
    return table


class TestRecordMaterialization:
    def test_creates_row(self, db_session: Session, project: Project) -> None:
        document = _seed_document(db_session, project)
        event = record_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            metadata={"bytes": 1024},
            tenant_id=project.tenant_id,
        )
        db_session.flush()
        assert event.asset_kind == "document"
        assert event.asset_id == document.id
        assert event.metadata_json is not None
        assert event.metadata_json["bytes"] == 1024
        assert event.metadata_json["provenance_envelope"]["output_assets"][0]["id"] == str(
            document.id
        )
        assert event.emitted_at is not None
        assert event.run_id is None

    def test_retries_produce_distinct_rows(self, db_session: Session, project: Project) -> None:
        """Append-only — two events for the same asset are not deduped."""
        run = _seed_run(db_session, project)
        document = _seed_document(db_session, project)
        e1 = record_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            run_id=run.id,
            tenant_id=project.tenant_id,
        )
        e2 = record_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            run_id=run.id,
            tenant_id=project.tenant_id,
        )
        db_session.flush()
        assert e1.id != e2.id

    def project_branch_id_is_optional(self, db_session: Session, project: Project) -> None:
        """Manual edits and imports don't have an associated run."""
        entity = _seed_entity(db_session, project)
        event = record_materialization(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=entity.id,
            tenant_id=project.tenant_id,
        )
        db_session.flush()
        assert event.run_id is None

    def test_oversized_metadata_rejected(self, db_session: Session, project: Project) -> None:
        """Producer-supplied metadata is bounded so a misbehaving
        worker can't flood the stream."""
        document = _seed_document(db_session, project)
        huge = {"blob": "x" * (MAX_MATERIALIZATION_METADATA_BYTES + 1)}
        with pytest.raises(MaterializationMetadataTooLargeError):
            record_materialization(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=document.id,
                metadata=huge,
                tenant_id=project.tenant_id,
            )

    def test_blocks_when_required_upstream_quality_not_passing(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.models.tables.data_quality_rules import DataQualityRule
        from backend.modules.quality import record_quality_run

        source = _seed_document(db_session, project, "Quality source")
        target = _seed_table(db_session, project, "Quality target")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=target.id,
            edge_type="produces",
            tenant_id=project.tenant_id,
        )
        rule = DataQualityRule(
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=source.id,
            name="source-required",
            rule_type="not_null",
            enabled=True,
            required=True,
        )
        db_session.add(rule)
        db_session.flush()
        record_quality_run(db_session, rule=rule, outcome="fail")

        with pytest.raises(MaterializationBlockedByQualityError):
            record_materialization(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=target.id,
                tenant_id=project.tenant_id,
            )

    def test_block_message_uses_documented_prefix(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # The frontend's `RunErrorMessage` parses this exact prefix
        # (`transformEditor/RunErrorMessage.tsx`, QUALITY_BLOCK_PREFIX)
        # to render the specialized blocked-by-quality panel. If a refactor
        # changes the wording the panel silently degrades to the generic
        # error banner — pin the contract.
        from backend.models.tables.data_quality_rules import DataQualityRule
        from backend.modules.quality import record_quality_run

        source = _seed_document(db_session, project, "Contract source")
        target = _seed_table(db_session, project, "Contract target")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=target.id,
            edge_type="produces",
            tenant_id=project.tenant_id,
        )
        rule = DataQualityRule(
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=source.id,
            name="contract-pinning-rule",
            rule_type="not_null",
            enabled=True,
            required=True,
        )
        db_session.add(rule)
        db_session.flush()
        record_quality_run(db_session, rule=rule, outcome="fail")

        with pytest.raises(MaterializationBlockedByQualityError) as excinfo:
            record_materialization(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=target.id,
                tenant_id=project.tenant_id,
            )
        message = str(excinfo.value)
        assert message.startswith("required upstream quality rules are not passing:")
        assert "contract-pinning-rule" in message


class TestLatestMaterialization:
    def test_returns_none_when_no_events(self, db_session: Session) -> None:
        result = latest_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=uuid.uuid4(),
        )
        assert result is None

    def test_returns_most_recent(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        # Seed out-of-order — insertion order must NOT decide the
        # returned row; ``emitted_at`` does.
        older = AssetMaterialization(
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=asset_id,
            emitted_at=now - timedelta(hours=1),
        )
        newer = AssetMaterialization(
            asset_kind=AssetKind.DOCUMENT.value,
            asset_id=asset_id,
            emitted_at=now,
        )
        db_session.add_all([newer, older])
        db_session.flush()

        result = latest_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
        )
        assert result is not None
        assert result.id == newer.id

    def test_scoped_by_kind(self, db_session: Session, project: Project) -> None:
        """Same asset_id on different kinds is possible and must not
        cross-contaminate the lookup."""
        document = _seed_document(db_session, project)
        record_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        db_session.flush()
        # Different kind, same id — should not be returned.
        result = latest_materialization(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        assert result is None

    def test_tenant_isolation(self, db_session: Session, project: Project) -> None:
        """A materialization recorded under tenant A doesn't surface
        when tenant B asks for the latest."""
        document = _seed_document(db_session, project)
        record_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        db_session.flush()

        own = latest_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        other = latest_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=uuid.uuid4(),
        )
        null_tenant = latest_materialization(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=None,
        )
        assert own is not None
        assert other is None
        # tenant_id=None matches NULL rows only; the seed had the project tenant.
        assert null_tenant is None
