"""Real stored-table imports retain their saved initiating person's authority."""

from __future__ import annotations

import uuid

import pandas as pd
import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.transactions import commit_snapshot
from backend.models.assets.materializations import AssetMaterialization
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _complete_queued_materialization,
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def remove_owned_lineage(world):
    yield
    with world.owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE created_by=:u"),
            {"u": world.f.principal.principal_id},
        )


def _sqlstate(error):
    return getattr(getattr(error, "orig", error), "pgcode", None)


def _prepare(w: World) -> uuid.UUID:
    with Session(w.owner_engine) as session:
        _seed_ontology(
            session,
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            entity_types=["person"],
            relationship_types=[("member_of", "person", "person")],
        )
        table = session.get(DataTable, w.table_id)
        mapping = _mapping(
            session,
            table,
            entity_type="person",
            identity_columns=["id"],
            name_column="name",
            property_mappings=[{"property": "team_id", "column": "name", "type": "string"}],
        )
        return mapping.id


def _run(w: World, mapping_id: uuid.UUID):
    with Session(w.owner_engine) as session:
        run = materialize_tabular_ontology_mapping(
            session,
            mapping=session.get(TabularOntologyMapping, mapping_id),
            datatable=session.get(DataTable, w.table_id),
            tenant_id=w.f.tenant,
            actor_id=uuid.UUID(w.f.principal.principal_id),
            include_inferred_relationships=False,
        )
        session.commit()
        assert run.status == "completed", run.failures
        return run.id


def _authority(w: World) -> None:
    with Session(w.owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,'user',:u,true)"
            ),
            {
                "t": w.f.tenant,
                "p": w.f.project,
                "d": w.f.dimension,
                "u": w.f.principal.principal_id,
            },
        )
        session.commit()


def _values(w: World, mapping_id: uuid.UUID) -> dict[str, str]:
    with Session(w.owner_engine) as session:
        return dict(
            session.execute(
                text(
                    "SELECT canonical_name,properties::jsonb->>'team_id' FROM entities "
                    "WHERE project_id=:p AND source_mapping_id=:mapping AND archived_at IS NULL"
                ),
                {"p": w.f.project, "mapping": mapping_id},
            ).all()
        )


def _attested(w: World, mapping_id: uuid.UUID) -> int:
    with Session(w.owner_engine) as session:
        return session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.access_input_evidence e JOIN entities x "
                "ON x.id=e.target_id WHERE x.project_id=:p AND x.source_mapping_id=:mapping"
            ),
            {"p": w.f.project, "mapping": mapping_id},
        )


def test_real_source_copy_is_attested_only_with_initiator_grant_authority(world, monkeypatch):
    w = world
    with system(monkeypatch):
        mapping = _prepare(w)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
        # New records are ordinary content: the import completes, but without
        # authority its rows carry no access evidence and grant nothing.
        _run(w, mapping)
        assert _values(w, mapping) == {name: name for name in "abcdefghij"}
        assert _attested(w, mapping) == 0
        _authority(w)
        frame = pd.DataFrame(
            {
                "id": list(range(10)),
                "score": [i * 10 for i in range(10)],
                "name": [f"reviewed-{i}" for i in range(10)],
            }
        )
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, w.table_id)
            commit_snapshot(
                session,
                datatable_id=w.table_id,
                df=frame,
                schema_snapshot=table.columns,
                idempotency_key="input-reviewed",
            )
            session.commit()
        _run(w, mapping)
        assert _values(w, mapping) == {f"reviewed-{i}": f"reviewed-{i}" for i in range(10)}
        assert _attested(w, mapping) > 0


def test_real_source_rerun_needs_current_grant_authority(world, monkeypatch):
    w = world
    with system(monkeypatch):
        mapping = _prepare(w)
        _run(w, mapping)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
        frame = pd.DataFrame(
            {
                "id": list(range(10)),
                "score": [i * 10 for i in range(10)],
                "name": [f"changed-{i}" for i in range(10)],
            }
        )
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, w.table_id)
            commit_snapshot(
                session,
                datatable_id=w.table_id,
                df=frame,
                schema_snapshot=table.columns,
                idempotency_key="input-update",
            )
            session.commit()
        with pytest.raises((DBAPIError, psycopg2.Error)) as error:
            _run(w, mapping)
        assert _sqlstate(error.value) == "42501"
        assert _values(w, mapping) == {name: name for name in "abcdefghij"}
        _authority(w)
        _run(w, mapping)
        assert _values(w, mapping) == {f"changed-{i}": f"changed-{i}" for i in range(10)}


def test_claimed_worker_restores_saved_actor_after_real_checkpoints(world, monkeypatch):
    w = world
    with system(monkeypatch):
        mapping_id = _prepare(w)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
        _authority(w)
        with Session(w.owner_engine) as session:
            run = enqueue_materialization_run(
                session,
                mapping=session.get(TabularOntologyMapping, mapping_id),
                datatable=session.get(DataTable, w.table_id),
                tenant_id=w.f.tenant,
                actor_id=uuid.UUID(w.f.principal.principal_id),
                include_inferred_relationships=False,
            )
            session.commit()
            completed = _complete_queued_materialization(
                session, run.id, lambda: Session(w.owner_engine), monkeypatch
            )
            assert completed.actor_id == uuid.UUID(w.f.principal.principal_id)
        assert _values(w, mapping_id) == {name: name for name in "abcdefghij"}


def test_watched_import_can_still_update_unrelated_public_fields(world, monkeypatch):
    w = world
    with system(monkeypatch):
        mapping_id = _prepare(w)
        _run(w, mapping_id)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
            mapping = session.get(TabularOntologyMapping, mapping_id)
            mapping.mapping_config = {
                **mapping.mapping_config,
                "property_mappings": [
                    *mapping.mapping_config["property_mappings"],
                    {"property": "public_score", "column": "score", "type": "number"},
                ],
            }
            session.add(mapping)
            frame = pd.DataFrame(
                {
                    "id": list(range(10)),
                    "score": [i * 10 + 1 for i in range(10)],
                    "name": list("abcdefghij"),
                }
            )
            table = session.get(DataTable, w.table_id)
            commit_snapshot(
                session,
                datatable_id=w.table_id,
                df=frame,
                schema_snapshot=table.columns,
                idempotency_key="public-input-update",
            )
            session.commit()
        _run(w, mapping_id)
        assert _values(w, mapping_id) == {name: name for name in "abcdefghij"}
        with Session(w.owner_engine) as session:
            values = session.scalars(
                text(
                    "SELECT properties::jsonb->>'public_score' FROM entities "
                    "WHERE source_mapping_id=:m ORDER BY canonical_name"
                ),
                {"m": mapping_id},
            ).all()
            assert [float(value) for value in values] == [i * 10 + 1 for i in range(10)]


def test_actorless_claimed_worker_uses_exact_reviewed_stored_source(world, monkeypatch):
    w = world
    with system(monkeypatch):
        mapping_id = _prepare(w)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
        _authority(w)
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, w.table_id)
            materialization = AssetMaterialization(
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                asset_kind="datatable",
                asset_id=w.table_id,
                metadata_json={"transaction_id": str(table.live_transaction_id)},
            )
            session.add(materialization)
            session.flush()
            approval = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO access_input_approvals(id,tenant_id,project_id,rule_id,"
                    "rule_version,actor_id,source_kind,mapping_id,materialization_id,"
                    "source_snapshot,completed_at) SELECT :id,:t,:p,r.id,r.version,:u,"
                    "'mapping',m.id,a.id,jsonb_build_object('mapping',to_jsonb(m),"
                    "'materialization',to_jsonb(a)),now() FROM access_rules r "
                    "JOIN tabular_ontology_mappings m ON m.id=:m "
                    "JOIN asset_materializations a ON a.id=:a WHERE r.project_id=:p"
                ),
                {
                    "id": approval,
                    "t": w.f.tenant,
                    "p": w.f.project,
                    "u": w.f.principal.principal_id,
                    "m": mapping_id,
                    "a": materialization.id,
                },
            )
            run = enqueue_materialization_run(
                session,
                mapping=session.get(TabularOntologyMapping, mapping_id),
                datatable=table,
                tenant_id=w.f.tenant,
                actor_id=None,
                include_inferred_relationships=False,
            )
            session.commit()
            completed = _complete_queued_materialization(
                session, run.id, lambda: Session(w.owner_engine), monkeypatch
            )
            assert completed.actor_id is None
            evidence = session.execute(
                text(
                    "SELECT DISTINCT e.approval_id,a.actor_id "
                    "FROM lodge_private.access_input_evidence e JOIN access_input_approvals a "
                    "ON a.id=e.approval_id WHERE e.project_id=:p AND e.target_id IN "
                    "(SELECT id FROM entities WHERE source_mapping_id=:m)"
                ),
                {"p": w.f.project, "m": mapping_id},
            ).all()
            assert evidence == [(approval, uuid.UUID(w.f.principal.principal_id))]
        assert _values(w, mapping_id) == {name: name for name in "abcdefghij"}


@pytest.mark.parametrize("change", ["actor", "source", "cancel", "lease", "deadline"])
def test_actual_copy_rechecks_saved_run_immediately_before_dml(world, monkeypatch, change):
    from backend.core.runtime import RunDeadlineExceeded, RunLeaseLost
    from backend.modules.ontology.projection.materialization_progress import (
        MaterializationCancelled,
    )
    from backend.modules.ontology.tabular_mapping.materialization import inserts

    w = world
    with system(monkeypatch):
        mapping_id = _prepare(w)
        real_insert = inserts.persist_new_tabular_entities
        assignment = {
            "actor": "actor_id=NULL",
            "source": "source_transaction_id=NULL",
            "cancel": "cancel_requested_at=now()",
            "lease": "lease_token=gen_random_uuid()",
            "deadline": "deadline_at=now()-interval '1 second'",
        }[change]

        def changed_saved_run(session, *args, **kwargs):
            session.execute(
                text(
                    f"UPDATE tabular_ontology_materialization_runs SET {assignment} "
                    "WHERE mapping_id=:m AND status='running'"
                ),
                {"m": mapping_id},
            )
            return real_insert(session, *args, **kwargs)

        monkeypatch.setattr(inserts, "persist_new_tabular_entities", changed_saved_run)
        expected = {"cancel": MaterializationCancelled, "deadline": RunDeadlineExceeded}.get(
            change, RunLeaseLost
        )
        with pytest.raises(expected):
            _run(w, mapping_id)
        assert _values(w, mapping_id) == {}
