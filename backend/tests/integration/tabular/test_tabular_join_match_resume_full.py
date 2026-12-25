"""End-to-end branch and provenance coverage for durable join-match retry.

Join-match ledger reuse runs only on the system worker's owner connection (the
prepared match table holds raw identity values under row security), so this
module runs on the worker's owner session inside the worker's system scope.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlmodel import Session, col

import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.join_match_build as join_match_build
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _seed_ontology
from backend.tests.integration.tabular.test_tabular_join_match_resume import (
    _fixture,
    _KillBeforeSecondRowBatchCommit,
    _WorkerKilled,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table
from backend.tests.support.worker_scratch import db_session as db_session
from backend.tests.support.worker_scratch import system_worker_access as system_worker_access

pytestmark = pytest.mark.integration


def test_full_retry_reuses_matches_but_rehydrates_current_branch_endpoint(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    system_worker_access: None,
) -> None:
    fixture = _fixture(db_session, project)
    db_session.delete(fixture["run"])
    fixture["source_table"].row_count = 3
    fixture["join_table"].row_count = 4
    fixture["source_mapping"].mapping_config = {
        **fixture["source_mapping"].mapping_config,
        "aggregation": "aggregate_per_identity",
        "property_provenance_mode": "row",
    }
    fixture["target_mapping"].mapping_config = {
        **fixture["target_mapping"].mapping_config,
        "property_provenance_mode": "row",
    }
    db_session.add(fixture["source_table"])
    db_session.add(fixture["join_table"])
    db_session.add(fixture["source_mapping"])
    db_session.add(fixture["target_mapping"])
    db_session.commit()
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["durable_join_source", "durable_join_target"],
        relationship_types=[("durably_targets", "durable_join_source", "durable_join_target")],
    )
    target_rows = [
        {"target_id": "t1", "name": "Target one"},
        {"target_id": "t2", "name": "Target two"},
    ]
    source_rows = [
        {"source_id": "s1", "name": "Source one"},
        {"source_id": "s2", "name": "Source two"},
        {"source_id": "s3", "name": "Source three"},
    ]
    join_rows = [
        {"source_id": "s1", "target_id": "t1", "start": "2020", "end": "2021"},
        {"source_id": "s1", "target_id": "t1", "start": "2023", "end": "2024"},
        {"source_id": "s2", "target_id": "t2", "start": None, "end": None},
        {"source_id": "s3", "target_id": "t1", "start": "2022", "end": "2022"},
    ]
    rows_by_table = {
        fixture["target_mapping"].datatable_id: target_rows,
        fixture["source_table"].id: source_rows,
        fixture["join_table"].id: join_rows,
    }
    import pyarrow as pa

    from backend.core.tables.transactions import change_rows
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.tests.integration.ontology.test_relationship_target_snapshot_types import _snapshot

    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    for table_id, table_rows in rows_by_table.items():
        table = db_session.get(DataTable, table_id)
        assert table is not None
        _snapshot(db_session, table, pa.Table.from_pylist(table_rows).schema, storage, tmp_path)
    db_session.commit()
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.input_plan.open_row_stream",
        fake_arrow_open_row_stream_by_table(rows_by_table, batch_size=1),
    )
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)
    target_run = materialization_core.materialize_tabular_ontology_mapping(
        db_session,
        mapping=fixture["target_mapping"],
        datatable=db_session.get(DataTable, fixture["target_mapping"].datatable_id),
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()
    target_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == target_run.id,
                col(EntityTabularContribution.relationship_id).is_(None),
            )
        )
    )
    target_by_identity = {
        contribution.identity_values["target_id"]: contribution.entity_id
        for contribution in target_contributions
    }
    original_t1_id = target_by_identity["t1"]
    assert original_t1_id is not None

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Durable join retry branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    builds = 0
    original_build = join_match_build.open_join_target_store

    def count_build(*args: Any, **kwargs: Any) -> JoinTargetStore:
        nonlocal builds
        builds += 1
        return original_build(*args, **kwargs)

    monkeypatch.setattr(join_match_build, "open_join_target_store", count_build)
    with project_branch_scope(branch.id):
        with pytest.raises(_WorkerKilled):
            materialization_core.materialize_tabular_ontology_mapping(
                db_session,
                mapping=fixture["source_mapping"],
                datatable=fixture["source_table"],
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
                phase_checkpoint=_KillBeforeSecondRowBatchCommit(db_session),
            )
        db_session.rollback()
        source_run = db_session.scalars(
            select(TabularOntologyMaterializationRun).where(
                col(TabularOntologyMaterializationRun.mapping_id) == fixture["source_mapping"].id
            )
        ).one()
        original_t1 = db_session.scalars(
            select(Entity)
            .where(col(Entity.id) == original_t1_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        current_t1 = ensure_working_copy(
            db_session,
            original_t1,
            resource_kind="entity",
            display_name=original_t1.canonical_name,
        )
        current_t1.canonical_name = "Target one on branch"
        db_session.add(current_t1)
        db_session.commit()
        completed = materialization_core.materialize_tabular_ontology_mapping(
            db_session,
            mapping=fixture["source_mapping"],
            datatable=fixture["source_table"],
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=source_run,
            phase_checkpoint=db_session.commit,
        )
        completed_status = completed.status
        completed_failures = completed.failures
        source_run_id = source_run.id
        current_t1_id = current_t1.id
        db_session.commit()

    assert completed_status == "completed", completed_failures
    assert builds == 1, "retry must replay matches without rescanning source or join rows"
    relationships = list(
        db_session.scalars(
            select(EntityRelationship)
            .where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == "durably_targets",
                col(EntityRelationship.project_branch_id) == branch_id,
            )
            .execution_options(include_all_project_branches=True)
        )
    )
    assert len(relationships) == 3
    assert sum(relationship.to_entity_id == current_t1_id for relationship in relationships) == 2
    assert all(relationship.to_entity_id != original_t1_id for relationship in relationships)
    assert {(relationship.valid_from, relationship.valid_to) for relationship in relationships} == {
        (
            datetime(2020, 1, 1, tzinfo=timezone.utc),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
        ),
        (
            datetime(2022, 1, 1, tzinfo=timezone.utc),
            datetime(2022, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
        ),
        (None, None),
    }
    relationship_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution)
            .where(
                col(EntityTabularContribution.materialization_run_id) == source_run_id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
            .execution_options(include_all_project_branches=True)
        )
    )
    assert len(relationship_contributions) == 3
    assert {tuple(sorted(row.source_columns)) for row in relationship_contributions} == {
        ("source_id",)
    }
    assert {row.identity_values["target_id"] for row in relationship_contributions} == {
        "t1",
        "t2",
    }
    assert {row.relationship_key for row in relationship_contributions} == {
        relationship.properties["_tabular"]["relationship_key"] for relationship in relationships
    }
    evidence = list(
        db_session.scalars(
            select(OntologyRelationshipContribution)
            .where(
                col(OntologyRelationshipContribution.project_id) == project.id,
                col(OntologyRelationshipContribution.project_branch_id) == branch_id,
                col(OntologyRelationshipContribution.relationship_type) == "durably_targets",
            )
            .execution_options(include_all_project_branches=True)
        )
    )
    assert len(evidence) == 3
    assert {row.relationship_id for row in evidence} == {
        relationship.id for relationship in relationships
    }
    assert {row.to_entity_id for row in evidence} == {
        current_t1_id,
        target_by_identity["t2"],
    }
    assert all(row.evidence_locator and row.evidence_locator.get("row_key") for row in evidence)
    assert {row.contribution_key for row in evidence} == {
        row.relationship_key for row in relationship_contributions
    }
