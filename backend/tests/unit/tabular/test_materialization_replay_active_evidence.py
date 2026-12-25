"""Exact generation membership reconciles a replay without deleting its prefix."""

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.rows as materialization_rows
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_CONTRIBUTION_ID,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    delete_stale_contribution_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _contribution, _provenance, _run
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _contribution_rows,
    _FencedCheckpoint,
    _install_native_sql_helpers,  # noqa: F401
    _kill_first_attempt,
    _mapping_fixture,
    _materialize,
    small_batches,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("small_batches", "native_scratch_for_small_tests")

@pytest.mark.parametrize("value_buffer", [False, True])
def test_exact_generation_preserves_entity_and_relationship_evidence(
    db_session: Session, project: Project, value_buffer: bool
):
    table, mapping = source_mapping(
        db_session, project, entity_type="shipment", identity_columns=["id"]
    )
    entity = source_entity(
        project, table_id=table.id, name="Shipment", entity_type="shipment", identity={"id": "1"}
    )
    db_session.add(entity)
    db_session.flush()
    run = _run(db_session, project, table.id, mapping.id)
    old_run = _run(db_session, project, table.id, mapping.id)
    retained = _contribution(
        db_session, project, table.id, mapping.id, old_run.id, entity.id, "retained"
    )
    stale = _contribution(db_session, project, table.id, mapping.id, run.id, entity.id, "removed")
    stale_id = stale.id
    provenance = _provenance(db_session, project, entity.id, mapping.id, run.id)
    provenance.entity_tabular_contribution_id = stale.id
    db_session.add(provenance)
    provenance_id = provenance.id
    edge = EntityRelationship(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=entity.id,
        to_entity_id=entity.id,
        relationship_type="related",
    )
    db_session.add(edge)
    db_session.flush()
    relationship = _contribution(
        db_session, project, table.id, mapping.id, run.id, None, "relation"
    )
    relationship.relationship_id = edge.id
    db_session.add(relationship)
    db_session.flush()
    scratch = RunScratch(db_session, run_id=run.id)
    result = MaterializedRows(scratch=scratch)
    result.record_materialized_entity(
        row_key="retained",
        entity=entity,
        identities={"id": "1"},
        identity_filter={"id": "1"},
        contribution_id=retained.id,
        is_new=False,
    )
    if value_buffer:
        result.pending_tabular_contribution_values.extend(
            [{"id": retained.id}, {"id": relationship.id}]
        )
    else:
        result.pending_tabular_contributions.extend([retained, relationship])
    # A stale generation's membership cannot keep rejected evidence alive.
    old_scratch = RunScratch(db_session, run_id=run.id, generation=uuid.uuid4())
    old_scratch.write_keys(KIND_CONTRIBUTION_ID, {str(stale.id): False})
    result.flush_scratch()
    assert scratch.count_keys(KIND_CONTRIBUTION_ID) == 1
    assert scratch.has_keys(KIND_CONTRIBUTION_ID, [str(relationship.id)]) == {str(relationship.id)}
    checkpoints = []
    count = delete_stale_contribution_rows(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        run=run,
        predecessor_mapping_ids=[],
        predecessor_relationship_mapping_ids=[],
        active_run_generation=scratch.generation,
        page_size=1,
        phase_checkpoint=lambda: checkpoints.append(True),
    )
    db_session.flush()
    db_session.expire_all()
    assert count == 1
    assert checkpoints == [True, True, True]
    assert db_session.get(EntityTabularContribution, retained.id) is not None
    assert db_session.get(EntityTabularContribution, relationship.id) is not None
    assert db_session.get(EntityTabularContribution, stale_id) is None
    assert db_session.get(OntologyPropertyProvenance, provenance_id) is None
    assert (
        len(
            list(
                db_session.scalars(
                    select(EntityTabularContribution).where(
                        EntityTabularContribution.mapping_id == mapping.id
                    )
                )
            )
        )
        == 2
    )



def test_large_invalid_resume_reuses_prefix_entities_and_evidence(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.tabular_mapping.materialization.existing_state as state

    monkeypatch.setattr(state, "LARGE_MATERIALIZATION_ROWS", 1)
    table, mapping = _mapping_fixture(db_session, project, suffix="-large-invalid")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    prefix = _contribution_rows(db_session, run.id)
    prefix_entity_ids = {row.row_key: row.entity_id for row in prefix}
    prefix_contribution_ids = {row.row_key: row.id for row in prefix}

    mapping.version += 1
    db_session.add(mapping)
    db_session.commit()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()

    contributions = _contribution_rows(db_session, run.id)
    assert completed.status == "completed"
    assert len(contributions) == len(_ROWS)
    assert len({row.row_key for row in contributions}) == len(_ROWS)
    final_entity_ids = {row.row_key: row.entity_id for row in contributions}
    assert prefix_entity_ids.items() <= final_entity_ids.items()
    assert prefix_contribution_ids.items() <= {row.row_key: row.id for row in contributions}.items()
    entities = list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.source_mapping_id) == mapping.id,
            )
        )
    )
    assert len(entities) == len(_ROWS)


@pytest.mark.parametrize("replay_failure", [False, True])
def test_invalid_replay_reconciles_missing_prefix_evidence(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    replay_failure: bool,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-reconcile")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    prefix = _contribution_rows(db_session, run.id)
    assert len(prefix) >= 2
    removed_id, retained_id = prefix[0].id, prefix[1].id
    removed_identity = prefix[0].identity_values["probe_id"]
    mapping.version += 1
    db_session.add(mapping)
    db_session.commit()
    original = materialization_rows._materialize_one_row

    def fail_removed(*args: Any, **kwargs: Any) -> None:
        if kwargs["row"]["probe_id"] == removed_identity:
            raise RowDataError("replay row is invalid")
        original(*args, **kwargs)

    if replay_failure:
        monkeypatch.setattr(materialization_rows, "_materialize_one_row", fail_removed)
    rows = _ROWS if replay_failure else [r for r in _ROWS if r["probe_id"] != removed_identity]
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=rows,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()
    final_ids = {r.id for r in _contribution_rows(db_session, run.id)}
    assert completed.status == ("completed_with_errors" if replay_failure else "completed")
    assert removed_id not in final_ids
    assert retained_id in final_ids
    assert len(final_ids) == len(_ROWS) - 1
