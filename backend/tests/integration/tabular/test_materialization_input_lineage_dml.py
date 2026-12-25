"""Every materialization write path is refused without authority and admitted with it.

Each case drives the real production function against the real governed tables
with the writer binding a claimed run installs, on native and Iceberg sources.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.integration.modeling.materialization_input_dml_support import (
    _count,
    _edges,
    _purge,
    _refused_then_admitted,
    _worker,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    remove_owned_lineage as remove_owned_lineage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import world as world

pytestmark = pytest.mark.integration


def test_bulk_entity_lineage_write_needs_authority(world, monkeypatch):
    from backend.models.assets.edges import EmitterEnvelope
    from backend.modules.ontology.tabular_mapping.materialization.provenance import (
        PendingTabularEntityLineage,
        write_tabular_entity_lineage,
    )

    w = world
    with _worker(w, monkeypatch, lineage=True) as worker:
        actor = uuid.UUID(w.f.principal.principal_id)

        def write(current: Session) -> None:
            assert (
                write_tabular_entity_lineage(
                    current,
                    pending=[
                        PendingTabularEntityLineage(
                            datatable_id=w.table_id,
                            entity_id=worker.people[0],
                            row_key="row-1",
                            identities={"id": 1},
                            mapping_id=worker.mapping_id,
                            materialization_run_id=worker.binding.run_id,
                            entity_type="person",
                            tenant_id=w.f.tenant,
                            actor_id=actor,
                            emitter=EmitterEnvelope(user_id=actor),
                        )
                    ],
                )
                == 1
            )

        _refused_then_admitted(w, worker.session, write, _edges(w))


def test_set_based_entity_lineage_write_needs_authority(world, monkeypatch):
    from backend.models.assets.edges import EmitterEnvelope
    from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
        write_tabular_entity_lineage_from_contributions,
    )

    w = world
    with _worker(w, monkeypatch, lineage=True) as worker:
        actor = uuid.UUID(w.f.principal.principal_id)
        contribution = EntityTabularContribution(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            datatable_id=w.table_id,
            mapping_id=worker.mapping_id,
            materialization_run_id=worker.binding.run_id,
            entity_id=worker.people[0],
            row_key="row-1",
            identity_values={"id": 1},
            source_transaction_id=worker.binding.transaction_id,
        )
        worker.session.add(contribution)
        worker.session.commit()
        run_id = worker.binding.run_id

        def write(current: Session) -> None:
            run = current.get(TabularOntologyMaterializationRun, run_id)
            assert (
                write_tabular_entity_lineage_from_contributions(
                    current,
                    run=run,
                    entity_type="person",
                    emitter=EmitterEnvelope(user_id=actor),
                    contribution_ids=[contribution.id],
                )
                # The row edge and its source snapshot pin.
                == 2
            )

        _refused_then_admitted(w, worker.session, write, _edges(w), value_free_refusal=True)


def test_completion_lineage_edge_needs_authority(world, monkeypatch):
    from types import SimpleNamespace

    from backend.models.assets.edges import EmitterEnvelope
    from backend.modules.ontology.tabular_mapping.materialization.completion_events import (
        _record_materialization_outputs,
    )

    w = world
    with _worker(w, monkeypatch, lineage=True) as worker:
        actor = uuid.UUID(w.f.principal.principal_id)

        def write(current: Session) -> None:
            _record_materialization_outputs(
                current,
                run=current.get(TabularOntologyMaterializationRun, worker.binding.run_id),
                mapping=current.get(TabularOntologyMapping, worker.mapping_id),
                datatable=current.get(DataTable, w.table_id),
                tenant_id=w.f.tenant,
                actor_id=actor,
                projection_run=SimpleNamespace(id=uuid.uuid4()),
                materialization_context={},
                lineage_emitter=EmitterEnvelope(user_id=actor),
                row_count=10,
                entity_count=10,
                relationship_count=0,
                failure_count=0,
                materialization_status="completed",
            )

        _refused_then_admitted(w, worker.session, write, _edges(w))


def test_stale_property_purge_needs_authority(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        _refused_then_admitted(
            w,
            worker.session,
            lambda current: _purge(w, worker, current),
            _count(w, "SELECT properties::text FROM entities WHERE id=:id", id=worker.people[0]),
        )


def test_ownership_overlay_after_purge_needs_authority(world, monkeypatch):
    """An action-owned value is re-asserted over the source's value by a guarded statement."""
    from backend.models.knowledge.entity_profiles import EntityProfile

    w = world
    with _worker(w, monkeypatch) as worker:
        with Session(w.owner_engine) as session:
            session.add(
                EntityProfile(
                    tenant_id=w.f.tenant,
                    project_id=w.f.project,
                    entity_id=worker.people[0],
                    display_name="Seed 0",
                    source_fingerprint="seed",
                    action_writeback={"properties": {"team_id": "owned"}},
                )
            )
            session.commit()
        # The first statement keeps the owned key, so only the overlay changes the value.
        _refused_then_admitted(
            w,
            worker.session,
            lambda current: _purge(w, worker, current),
            _count(w, "SELECT properties::text FROM entities WHERE id=:id", id=worker.people[0]),
        )
