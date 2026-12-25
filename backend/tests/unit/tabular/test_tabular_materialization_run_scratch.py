"""Bounded, durable state for the tabular materialization row loop."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ASSERTION_ID,
    KIND_ENTITY_KEY,
    KIND_RELATIONSHIP_ID,
    KIND_RELATIONSHIP_KEY,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

pytestmark = pytest.mark.integration


def _run(db_session: Session, project: Project) -> TabularOntologyMaterializationRun:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Scratch ledger probe",
        pg_table_name="test_scratch_ledger_probe",
        source_path="test://scratch-ledger-probe",
        source_filename="probe.csv",
        columns=[{"name": "source_id", "type": "TEXT"}],
        row_count=2,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Scratch ledger probe",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "scratch_probe", "identity_columns": ["source_id"]},
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    db_session.add(run)
    db_session.flush()
    return run


def test_run_scratch_preserves_windows_and_deduplicates_keys(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    first_entity = uuid.uuid4()
    second_entity = uuid.uuid4()
    contribution_ids = [uuid.uuid4(), uuid.uuid4()]

    scratch.write_entities(
        [
            {
                "ordinal": 0,
                "row_key": "row-1",
                "entity_id": first_entity,
                "contribution_id": contribution_ids[0],
                "is_new": True,
                "compiled_existing": False,
                "changed": False,
                "property_purged": False,
            }
        ]
    )
    scratch.write_entities(
        [
            {
                "ordinal": 2,
                "row_key": "row-3",
                "entity_id": first_entity,
                "contribution_id": uuid.uuid4(),
                "is_new": True,
                "compiled_existing": False,
                "changed": False,
                "property_purged": False,
            }
        ]
    )
    scratch.write_entities(
        [
            {
                "ordinal": 1,
                "row_key": "row-2",
                "entity_id": second_entity,
                "contribution_id": contribution_ids[1],
                "is_new": False,
                "compiled_existing": True,
                "changed": True,
                "property_purged": False,
            }
        ]
    )

    assert scratch.write_keys(KIND_ENTITY_KEY, {"row-1": False}) == {"row-1"}
    assert scratch.write_keys(
        KIND_ENTITY_KEY,
        {"row-1": False, "row-2": False},
    ) == {"row-2"}
    assert scratch.write_keys(KIND_RELATIONSHIP_KEY, {"edge-a": False}) == {"edge-a"}
    relationship_id = uuid.uuid4()
    assert scratch.write_keys(
        KIND_RELATIONSHIP_ID,
        {str(relationship_id): True},
    ) == {str(relationship_id)}

    assert scratch.count_entities() == 3
    assert scratch.count_entities(is_new=True) == 2
    assert scratch.count_keys(KIND_ENTITY_KEY) == 2
    assert scratch.next_entity_ordinal() == 3
    assert list(scratch.entity_id_windows(1)) == [
        [first_entity],
        [second_entity],
        [first_entity],
    ]
    distinct_windows = list(scratch.entity_id_windows(1, distinct=True))
    assert len(distinct_windows) == 2
    assert {entity_id for window in distinct_windows for entity_id in window} == {
        first_entity,
        second_entity,
    }
    assert scratch.entity_refs(["row-1", "row-2"])["row-2"].entity.id == second_entity
    assert scratch.new_entity_ids([first_entity, second_entity]) == {first_entity}
    assert list(scratch.entity_id_windows(5, "projection_refresh", distinct=True)) == [
        [second_entity]
    ]
    assert (
        list(
            scratch.entity_id_windows(
                5,
                "projection_refresh",
                distinct=True,
                include_compiled_existing=False,
            )
        )
        == []
    )
    rows = MaterializedRows(scratch=scratch)
    assert (
        list(
            rows.entity_id_windows(
                5,
                "projection_refresh",
                distinct=True,
                include_compiled_existing=False,
            )
        )
        == []
    )

    scratch.mark_property_purged([second_entity])
    assert list(scratch.entity_id_windows(5, "indexable")) == [
        [first_entity, second_entity, first_entity]
    ]

    scratch.clear()
    assert scratch.count_entities() == 0
    assert scratch.count_keys(KIND_ENTITY_KEY) == 0


def test_run_scratch_pages_deferred_edges(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_deferred_edges(
        [
            {
                "ordinal": ordinal,
                "mapping_ordinal": ordinal % 2,
                "target_row_key": f"row-{ordinal}",
                "payload": {"source": ordinal},
            }
            for ordinal in range(3)
        ]
    )

    assert list(scratch.deferred_edge_windows(2)) == [
        [(0, "row-0", {"source": 0}), (1, "row-1", {"source": 1})],
        [(0, "row-2", {"source": 2})],
    ]
    assert scratch.next_deferred_ordinal() == 3


def test_materialized_rows_deduplicates_missing_aggregate_identity_across_windows(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    rows = MaterializedRows(scratch=RunScratch(db_session, run_id=run.id))

    assert rows.first_unmaterialized_row("missing-row") is True
    assert rows.first_unmaterialized_row("missing-row") is False
    rows.flush_scratch()
    assert rows.unmaterialized_row_keys == set()

    rows.prefetch_unmaterialized_rows(["missing-row"])
    assert rows.first_unmaterialized_row("missing-row") is False


def test_materialized_rows_does_not_duplicate_successful_entity_keys(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    rows = MaterializedRows(scratch=scratch)
    entity_id = uuid.uuid4()
    rows.seen_entity_keys.add("successful-row")
    rows.record_materialized_entity(
        row_key="successful-row",
        entity=_EntityEndpointRef(
            id=entity_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        identities={"id": "successful-row"},
        identity_filter={"id": "successful-row"},
        contribution_id=uuid.uuid4(),
        is_new=True,
    )
    rows.flush_scratch()

    assert scratch.count_entities() == 1
    assert scratch.count_keys(KIND_ENTITY_KEY) == 0
    assert list(scratch.missing_entity_key_windows(["successful-row", "missing-row"])) == [
        ["missing-row"]
    ]


def test_relationship_observations_are_the_authoritative_run_key_ledger(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    relationship_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_relationship_observations ("
            "run_id, generation, mapping_id, row_key, relationship_id, branch_scope_id, "
            "bundle_id, created_at, updated_at, tenant_id, project_id, source_entity_id, "
            "target_entity_id, evidence_id, mapping_ordinal) VALUES ("
            ":run_id, :generation, :mapping_id, 'row', :relationship_id, :branch_scope_id, "
            ":bundle_id, now(), now(), :tenant_id, :project_id, :source_id, :target_id, "
            ":evidence_id, 0)"
        ),
        {
            "run_id": run.id,
            "generation": scratch.generation,
            "mapping_id": run.mapping_id,
            "relationship_id": relationship_id,
            "branch_scope_id": uuid.uuid4(),
            "bundle_id": uuid.uuid4(),
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "source_id": uuid.uuid4(),
            "target_id": uuid.uuid4(),
            "evidence_id": evidence_id,
        },
    )

    relationship_key = f"bundled:{evidence_id}"
    assert scratch.has_keys(KIND_RELATIONSHIP_KEY, [relationship_key]) == {relationship_key}
    assert scratch.has_keys(KIND_ASSERTION_ID, [str(evidence_id)]) == {str(evidence_id)}
    assert scratch.count_keys(KIND_RELATIONSHIP_KEY) == 1
    assert scratch.count_keys(KIND_ASSERTION_ID) == 1
    assert scratch.count_keys(KIND_RELATIONSHIP_KEY, is_new=True) == 0
    assert scratch.count_keys(KIND_RELATIONSHIP_KEY, is_new=False) == 1
    assert scratch.count_keys(KIND_RELATIONSHIP_ID, is_new=True) == 0
    assert scratch.count_keys(KIND_RELATIONSHIP_ID, is_new=False) == 0

    new_id, existing_id = uuid.uuid4(), uuid.uuid4()
    scratch.write_keys(
        KIND_RELATIONSHIP_ID,
        {str(new_id): True, str(existing_id): False},
    )
    other_evidence_id = uuid.uuid4()
    scratch.write_keys(
        KIND_RELATIONSHIP_KEY,
        {relationship_key: False, f"bundled:{other_evidence_id}": False},
    )
    scratch.write_keys(
        KIND_ASSERTION_ID,
        {str(evidence_id): False, str(other_evidence_id): False},
    )
    assert scratch.has_keys(KIND_RELATIONSHIP_ID, [str(new_id), str(existing_id)]) == {
        str(new_id),
        str(existing_id),
    }
    assert scratch.count_keys(KIND_RELATIONSHIP_ID, is_new=True) == 1
    assert scratch.count_keys(KIND_RELATIONSHIP_ID, is_new=False) == 1
    assert scratch.count_keys(KIND_RELATIONSHIP_KEY) == 2
    assert scratch.count_keys(KIND_ASSERTION_ID) == 2
    assert scratch.count_keys(KIND_RELATIONSHIP_KEY, is_new=False) == 2


def test_relationship_observation_staging_preserves_distinct_evidence_and_folds_exact_duplicates(
    db_session: Session,
    project: Project,
) -> None:
    """The scratch identity is the complete mapped observation, not edge id alone."""
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    mapping_id = run.mapping_id
    source_id = uuid.uuid4()
    relationship_id = uuid.uuid4()
    target_one, target_two = uuid.uuid4(), uuid.uuid4()
    evidence_one, evidence_two = uuid.uuid4(), uuid.uuid4()
    bundle = new_relationship_bundle_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=mapping_id,
        projection_run_id=uuid.uuid4(),
        relationship_projection_run_id=uuid.uuid4(),
        source_entity_id=source_id,
        row_key="row-1",
    )
    bundle["branch_scope_id"] = uuid.UUID(int=0)
    append_relationship_bundle_observation(
        bundle,
        relationship_id=relationship_id,
        target_entity_id=target_one,
        evidence_id=evidence_one,
        mapping_ordinal=0,
        valid_from=datetime(2026, 1, 2, tzinfo=UTC),
        valid_to=None,
    )
    append_relationship_bundle_observation(
        bundle,
        relationship_id=relationship_id,
        target_entity_id=target_two,
        evidence_id=evidence_two,
        mapping_ordinal=1,
        valid_from=None,
        valid_to=datetime(2026, 2, 3, tzinfo=UTC),
    )
    stage_relationship_bundle_observations(
        db_session, [bundle], run_id=run.id, generation=scratch.generation
    )
    rows = db_session.execute(
        text(
            "SELECT relationship_id, target_entity_id, evidence_id, mapping_ordinal, "
            "valid_from, valid_to "
            "FROM tabular_materialization_run_relationship_observations "
            "WHERE run_id=:run_id ORDER BY mapping_ordinal"
        ),
        {"run_id": run.id},
    ).all()
    assert [
        (row.relationship_id, row.target_entity_id, row.evidence_id, row.mapping_ordinal)
        for row in rows
    ] == [
        (relationship_id, target_one, evidence_one, 0),
        (relationship_id, target_two, evidence_two, 1),
    ]

    duplicate = {**bundle}
    duplicate["relationship_ids"] = [relationship_id, relationship_id]
    duplicate["target_entity_ids"] = [target_one, target_one]
    duplicate["evidence_ids"] = [evidence_one, evidence_one]
    duplicate["mapping_ordinals"] = [0, 0]
    duplicate["valid_from_values"] = [
        datetime(2026, 1, 1, tzinfo=UTC),
        datetime(2026, 1, 2, tzinfo=UTC),
    ]
    duplicate["valid_to_values"] = [datetime(2026, 1, 5, tzinfo=UTC), None]
    stage_relationship_bundle_observations(
        db_session, [duplicate], run_id=run.id, generation=scratch.generation
    )
    folded = db_session.execute(
        text(
            "SELECT valid_from, valid_to "
            "FROM tabular_materialization_run_relationship_observations "
            "WHERE run_id=:run_id AND relationship_id=:relationship_id "
            "AND mapping_ordinal=0"
        ),
        {"run_id": run.id, "relationship_id": relationship_id},
    ).one()
    assert folded.valid_from.replace(tzinfo=UTC) == datetime(2026, 1, 1, tzinfo=UTC)
    assert folded.valid_to.replace(tzinfo=UTC) == datetime(2026, 1, 5, tzinfo=UTC)


def test_key_stage_is_transaction_safe_across_commit_and_rollback(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)

    assert scratch.write_keys(KIND_ENTITY_KEY, {"before-commit": False}) == {"before-commit"}
    db_session.commit()
    assert scratch.write_keys(KIND_ENTITY_KEY, {"after-commit": False}) == {"after-commit"}

    assert scratch.write_keys(KIND_ENTITY_KEY, {"rolled-back": False}) == {"rolled-back"}
    db_session.rollback()
    assert scratch.write_keys(KIND_ENTITY_KEY, {"rolled-back": False}) == {"rolled-back"}


def test_key_stage_survives_connection_wrapper_recheckout(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    db_session.commit()
    bind = db_session.get_bind()

    with Session(bind) as first:
        scratch = RunScratch(first, run_id=run.id)
        generation = scratch.generation
        assert scratch.write_keys(KIND_ENTITY_KEY, {"first": False}) == {"first"}
        first.commit()

    with Session(bind) as second:
        scratch = RunScratch(second, run_id=run.id, generation=generation)
        assert scratch.write_keys(KIND_ENTITY_KEY, {"second": False}) == {"second"}
        second.commit()

    with Session(bind) as third:
        scratch = RunScratch(third, run_id=run.id, generation=generation)
        assert scratch.write_keys(KIND_ENTITY_KEY, {"third": False}) == {"third"}
