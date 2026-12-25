"""Every materialization write path that changes a grant input needs authority.

A new entity is kept without authority but carries no access evidence.

Each case drives the real production function against the real governed tables
with the writer binding a claimed run installs, on native and Iceberg sources.
"""

from __future__ import annotations

import uuid

import pandas as pd
import psycopg2
import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.transactions import commit_snapshot
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.modeling.materialization_input_dml_support import (
    _count,
    _kept_inert_then_attested,
    _refused_then_admitted,
    _relationship_exists,
    _seed_relationship_support,
    _worker,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.tabular.test_materialization_input_writer import (
    _authority,
    _prepare,
    _run,
    _sqlstate,
    _values,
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
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


def test_implicit_orm_flush_insert_is_inert_until_authorized(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        session = worker.session

        def write(current: Session) -> None:
            current.add(
                Entity(
                    project_id=w.f.project,
                    tenant_id=w.f.tenant,
                    entity_type="person",
                    canonical_name="Flushed",
                    properties={"team_id": "flushed"},
                )
            )

        _kept_inert_then_attested(w, session, write, "Flushed")


def test_implicit_orm_flush_update_needs_authority(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        session, ids = worker.session, worker.people

        def write(current: Session) -> None:
            person = current.get(Entity, ids[0])
            person.properties = {"team_id": "moved"}
            current.add(person)

        _refused_then_admitted(
            w,
            session,
            write,
            _count(w, "SELECT properties::text FROM entities WHERE id=:id", id=ids[0]),
        )


def test_implicit_orm_flush_relationship_needs_authority(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        session, ids = worker.session, worker.people

        def write(current: Session) -> None:
            current.add(
                EntityRelationship(
                    project_id=w.f.project,
                    tenant_id=w.f.tenant,
                    from_entity_id=ids[1],
                    to_entity_id=ids[2],
                    relationship_type="member_of",
                )
            )

        _refused_then_admitted(
            w,
            session,
            write,
            _count(w, "SELECT id FROM entity_relationships WHERE project_id=:p"),
        )


def test_implicit_orm_flush_delete_needs_authority(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        session, ids = worker.session, worker.people

        def write(current: Session) -> None:
            current.delete(current.get(Entity, ids[2]))

        _refused_then_admitted(
            w,
            session,
            write,
            _count(w, "SELECT id FROM entities WHERE id=:id", id=ids[2]),
        )


def test_batch_relationship_copy_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
        _RELATIONSHIP_INSERT_COLUMNS,
        persist_relationship_insert_values,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        ids = worker.people

        def write(current: Session) -> None:
            now = utcnow()
            row = dict.fromkeys(_RELATIONSHIP_INSERT_COLUMNS)
            row.update(
                id=uuid.uuid4(),
                created_at=now,
                updated_at=now,
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                from_entity_id=ids[1],
                to_entity_id=ids[2],
                relationship_type="member_of",
                properties={},
                review_status="accepted",
            )
            persist_relationship_insert_values(current, relationships=[row])

        _refused_then_admitted(
            w,
            worker.session,
            write,
            _count(w, "SELECT id FROM entity_relationships WHERE project_id=:p"),
        )


def test_stale_entity_archive_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
        archive_materialization_entity_ids,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        ids = worker.people

        def write(current: Session) -> None:
            archive_materialization_entity_ids(
                current, ids[:1], project_id=w.f.project, tenant_id=w.f.tenant
            )

        _refused_then_admitted(
            w,
            worker.session,
            write,
            _count(w, "SELECT archived_at FROM entities WHERE id=:id", id=ids[0]),
        )


def test_legacy_contribution_cleanup_relationship_delete_needs_authority(world, monkeypatch):
    from backend.modules.ontology.relationship_contributions.legacy_cleanup import (
        delete_stale_relationship_contributions,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        _seed_relationship_support(w, worker)

        def write(current: Session) -> None:
            assert delete_stale_relationship_contributions(
                current,
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                projector_id="dml-projector",
                write_scope="dml-scope",
                active_contribution_keys=[],
            ) == (1, 1)

        _refused_then_admitted(w, worker.session, write, _relationship_exists(w, worker))


def test_paged_contribution_cleanup_relationship_delete_needs_authority(world, monkeypatch):
    from backend.modules.ontology.relationship_contributions.cleanup import (
        delete_stale_relationship_contributions_using_active_key_table,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        _seed_relationship_support(w, worker)

        def write(current: Session) -> None:
            assert delete_stale_relationship_contributions_using_active_key_table(
                current,
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                projector_id="dml-projector",
                write_scope="dml-scope",
                active_key_run_id=worker.binding.run_id,
                active_key_generation=uuid.uuid4(),
                delete_all_in_scope=True,
            ) == (1, 1)

        _refused_then_admitted(w, worker.session, write, _relationship_exists(w, worker))


def test_legacy_stale_edge_delete_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
        delete_legacy_stale_relationship_edges,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        _seed_relationship_support(w, worker)

        def write(current: Session) -> None:
            assert (
                delete_legacy_stale_relationship_edges(
                    current,
                    datatable=current.get(DataTable, w.table_id),
                    project_id=w.f.project,
                    tenant_id=w.f.tenant,
                    seen_relationship_keys=set(),
                    seen_relationship_ids=set(),
                    mapping_ids=[worker.mapping_id],
                )
                == 1
            )

        _refused_then_admitted(w, worker.session, write, _relationship_exists(w, worker))


def test_real_source_row_removal_archive_needs_authority(world, monkeypatch):
    """A rerun over a source that lost a row archives its entity only with authority."""
    w = world
    names = list("abcdefghij")
    with system(monkeypatch):
        mapping_id = _prepare(w)
        _run(w, mapping_id)
        with Session(w.owner_engine) as session:
            _setup(session, w.f)
            table = session.get(DataTable, w.table_id)
            commit_snapshot(
                session,
                datatable_id=w.table_id,
                df=pd.DataFrame(
                    {
                        "id": list(range(9)),
                        "score": [i * 10 for i in range(9)],
                        "name": names[:9],
                    }
                ),
                schema_snapshot=table.columns,
                idempotency_key="row-removed",
            )
            session.commit()
        with pytest.raises((DBAPIError, psycopg2.Error)) as error:
            _run(w, mapping_id)
        assert _sqlstate(error.value) == "42501"
        assert _values(w, mapping_id) == {name: name for name in names}
        _authority(w)
        _run(w, mapping_id)
        assert _values(w, mapping_id) == {name: name for name in names[:9]}
