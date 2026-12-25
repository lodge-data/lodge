"""Crash/retry coverage for reducing-mode relationship materialization."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.targets as materialization_targets
from backend.models.knowledge.entities import EntityRelationship
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table

pytestmark = pytest.mark.integration


class _WorkerKilled(RuntimeError):
    pass


class _KillBeforeSecondRowBatchCommit:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.committed_row_batches = 0

    def __call__(self) -> None:
        cursor = next(
            iter(
                self.session.scalars(
                    select(TabularMaterializationRunCursor).order_by(
                        col(TabularMaterializationRunCursor.updated_at).desc()
                    )
                )
            ),
            None,
        )
        if cursor is not None and cursor.rows_committed > 0:
            if self.committed_row_batches == 1:
                raise _WorkerKilled("killed before second row-batch commit")
            self.committed_row_batches += 1
        self.session.commit()


def test_reducing_retry_preserves_every_source_row_relationships(
    db_session: Session,
    project: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A retry may skip entity rows, never the raw relationship pass."""
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    source_type = "resume_relationship_source"
    target_type = "resume_relationship_target"
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=[source_type, target_type],
        relationship_types=[("resume_source_targets", source_type, target_type)],
        # s1 names two targets, and every source row's edge must survive.
        cardinalities={"resume_source_targets": "many_to_many"},
    )
    target_rows = [
        {"target_id": "t1", "name": "Target one"},
        {"target_id": "t2", "name": "Target two"},
    ]
    target_table = _datatable(
        db_session,
        project,
        name="Resume relationship targets",
        columns=_columns("target_id", "name"),
        pk_columns=["target_id"],
        row_count=len(target_rows),
    )
    target_mapping = _mapping(
        db_session,
        target_table,
        entity_type=target_type,
        identity_columns=["target_id"],
        name_column="name",
    )
    source_rows = [
        {"source_id": "s1", "target_id": "t1", "name": "Source one old"},
        {"source_id": "s1", "target_id": "t2", "name": "Source one new"},
        {"source_id": "s2", "target_id": "t2", "name": "Source two"},
        {"source_id": "s3", "target_id": "t1", "name": "Source three"},
    ]
    source_table = _datatable(
        db_session,
        project,
        name="Resume relationship sources",
        columns=_columns("source_id", "target_id", "name"),
        pk_columns=["source_id"],
        row_count=len(source_rows),
    )
    source_mapping = _mapping(
        db_session,
        source_table,
        entity_type=source_type,
        identity_columns=["source_id"],
        name_column="name",
        relationship_mappings=[
            {
                "source_columns": ["target_id"],
                "target_identity_columns": ["target_id"],
                "target_mapping_id": str(target_mapping.id),
                "target_entity_type": target_type,
                "relationship_type": "resume_source_targets",
            }
        ],
    )
    source_mapping.mapping_config = {
        **source_mapping.mapping_config,
        "aggregation": "aggregate_per_identity",
    }
    db_session.add(source_mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_open_row_stream_by_table({target_table.id: target_rows, source_table.id: source_rows}),
    )
    target_run = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=target_mapping,
        datatable=target_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        phase_checkpoint=db_session.commit,
    )

    target_preloads = 0
    original_preload = materialization_targets._load_bounded_relationship_target_entities

    def count_target_preload(*args: Any, **kwargs: Any) -> Any:
        nonlocal target_preloads
        target_preloads += 1
        return original_preload(*args, **kwargs)

    monkeypatch.setattr(
        materialization_targets,
        "_load_bounded_relationship_target_entities",
        count_target_preload,
    )
    with pytest.raises(_WorkerKilled):
        tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=source_mapping,
            datatable=source_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=_KillBeforeSecondRowBatchCommit(db_session),
        )
    db_session.rollback()
    source_run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == source_mapping.id
        )
    ).one()
    cursor = db_session.get(TabularMaterializationRunCursor, source_run.id)
    assert cursor is not None
    committed_prefix = cursor.rows_committed
    assert committed_prefix == 2

    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=source_run,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()

    assert completed.status == "completed", completed.failures
    assert completed.relationship_count == len(source_rows)
    assert completed.entity_count == 3
    source_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == source_run.id,
                col(EntityTabularContribution.relationship_id).is_(None),
            )
        )
    )
    source_id_by_row_key = {
        contribution.row_key: contribution.identity_values["source_id"]
        for contribution in source_contributions
    }
    source_entity_id_by_source_id = {
        contribution.identity_values["source_id"]: contribution.entity_id
        for contribution in source_contributions
    }
    target_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == target_run.id,
                col(EntityTabularContribution.relationship_id).is_(None),
            )
        )
    )
    target_id_by_entity_id = {
        contribution.entity_id: contribution.identity_values["target_id"]
        for contribution in target_contributions
    }
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(EntityTabularContribution)
            .where(
                col(EntityTabularContribution.materialization_run_id) == source_run.id,
                col(EntityTabularContribution.relationship_id).is_(None),
            )
        )
        == 3
    )
    relationships = list(
        db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.source_asset_id) == source_table.id,
                col(EntityRelationship.relationship_type) == "resume_source_targets",
            )
        )
    )
    actual_relationship_provenance = [
        (
            source_id_by_row_key[relationship.properties["_tabular"]["row_key"]],
            target_id_by_entity_id[relationship.to_entity_id],
            relationship.properties["_tabular"]["row_key"],
            relationship.from_entity_id,
        )
        for relationship in relationships
    ]
    expected_relationship_provenance = [
        (
            row["source_id"],
            row["target_id"],
            next(
                contribution.row_key
                for contribution in source_contributions
                if contribution.identity_values["source_id"] == row["source_id"]
            ),
            source_entity_id_by_source_id[row["source_id"]],
        )
        for row in source_rows
    ]
    assert sorted(actual_relationship_provenance, key=lambda item: item[:2]) == sorted(
        expected_relationship_provenance, key=lambda item: item[:2]
    )
    relationship_contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == source_run.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        )
    )
    actual_contribution_provenance = [
        (
            source_id_by_row_key[contribution.row_key],
            contribution.identity_values["target_id"],
            contribution.row_key,
            tuple(sorted(contribution.source_columns.items())),
            tuple(sorted(contribution.identity_values.items())),
        )
        for contribution in relationship_contributions
    ]
    expected_contribution_provenance = [
        (
            row["source_id"],
            row["target_id"],
            next(
                contribution.row_key
                for contribution in source_contributions
                if contribution.identity_values["source_id"] == row["source_id"]
            ),
            (("target_id", row["target_id"]),),
            (("target_id", row["target_id"]),),
        )
        for row in source_rows
    ]
    assert sorted(actual_contribution_provenance) == sorted(expected_contribution_provenance)
    assert {
        relationship.properties["_tabular"]["relationship_key"] for relationship in relationships
    } == {contribution.relationship_key for contribution in relationship_contributions}
    assert target_preloads == 1, "retry should use bounded direct target windows"
