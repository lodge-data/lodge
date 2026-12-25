"""The operator repair is bounded, scoped, resumable and leaves intact evidence alone."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.scripts.repairs.repair_tabular_entity_lineage import repair_page
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _datatable, _mapping


@pytest.mark.parametrize("branched", [False, True])
def test_repair_preview_apply_resume_and_scope(
    db_session: Session, project: Project, branched: bool
) -> None:
    table = _datatable(db_session, project, name="Lineage repair", columns=[], row_count=2)
    branch_id = None
    if branched:
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Lineage repair branch"
        )
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    with project_branch_scope(branch_id):
        mapping = _mapping(
            db_session, table, entity_type="account", identity_columns=["id"], name_column=None
        )
        producer = TabularOntologyMaterializationRun(
            project_branch_id=branch_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="failed",
            started_at=utcnow() - timedelta(hours=1),
            completed_at=utcnow(),
        )
        latest = TabularOntologyMaterializationRun(
            project_branch_id=branch_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="completed",
            completed_at=utcnow(),
        )
        db_session.add_all([producer, latest])
        db_session.flush()
        for index in range(2):
            entity = Entity(
                project_branch_id=branch_id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="account",
                canonical_name=f"Account {index}",
                properties={},
            )
            db_session.add(entity)
            db_session.flush()
            db_session.add(
                EntityTabularContribution(
                    project_branch_id=branch_id,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    datatable_id=table.id,
                    mapping_id=mapping.id,
                    materialization_run_id=producer.id,
                    entity_id=entity.id,
                    row_key=f"row-{index}",
                    identity_values={"id": index},
                )
            )
        db_session.flush()
    kwargs = dict(
        run_id=latest.id, tenant_id=project.tenant_id, project_id=project.id, batch_size=1
    )

    def edges():
        with project_branch_scope(branch_id):
            return db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == table.id)).all()

    db_session.expunge_all()
    preview = repair_page(db_session, **kwargs)
    assert (preview["scanned"], preview["missing"], preview["inserted"]) == (1, 1, 0)
    assert edges() == []
    first = repair_page(db_session, **kwargs, apply=True)
    assert first["inserted"] == 1
    # Admission uses this same transaction-scoped key; a second connection
    # cannot admit a new attempt until the repair page commits.
    with db_session.get_bind().engine.connect() as other:
        assert (
            other.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"tabular-materialization:mapping:{mapping.id}"},
            ).scalar_one()
            is False
        )
    (existing,) = edges()
    assert existing.edge_metadata["materialization_run_id"] == str(producer.id)
    edge_id, updated_at = existing.id, existing.updated_at
    again = repair_page(db_session, **kwargs, apply=True)
    assert again["missing"] == again["inserted"] == 0
    with project_branch_scope(branch_id):
        db_session.refresh(existing)
    assert (existing.id, existing.updated_at) == (edge_id, updated_at)
    cursor = first["next_cursor"]
    cursor["after_id"] = uuid.UUID(cursor["after_id"])
    second = repair_page(db_session, **kwargs, **cursor, apply=True)
    assert second["inserted"] == 1
    cursor = second["next_cursor"]
    cursor["after_id"] = uuid.UUID(cursor["after_id"])
    assert repair_page(db_session, **kwargs, **cursor)["next_cursor"] is None
    with pytest.raises(ValueError, match="tenant and project"):
        repair_page(db_session, **{**kwargs, "tenant_id": uuid.uuid4()})
    with project_branch_scope(branch_id):
        newer = TabularOntologyMaterializationRun(
            project_branch_id=branch_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="queued",
            started_at=utcnow() + timedelta(seconds=1),
        )
        db_session.add(newer)
        db_session.flush()
    with pytest.raises(ValueError, match="superseded"):
        repair_page(db_session, **kwargs, apply=True)
