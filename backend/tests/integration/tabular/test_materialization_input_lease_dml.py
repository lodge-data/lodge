"""Every materialization write path is refused without authority and admitted with it.

Each case drives the real production function against the real governed tables
with the writer binding a claimed run installs, on native and Iceberg sources.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
)
from backend.modules.ontology.projection.async_runs import (
    enqueue_materialization_run,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.modeling.materialization_input_dml_support import (
    _change_run,
    _count,
    _envelope,
    _evidence,
    _refused_then_admitted,
    _side_write,
    _worker,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    _authority,
    _prepare,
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


def test_fenced_side_session_attests_only_with_authority(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        # A new entity is ordinary content: kept, but with no access evidence.
        _side_write(w, worker)
        assert _evidence(w, "Side written") == (1, 0)
        _authority(w)
        _side_write(w, worker)
        created, attested = _evidence(w, "Side written")
        assert created == 2 and attested > 0


@pytest.mark.parametrize("change", ["replaced", "cancelled", "expired", "deadline"])
def test_fenced_side_session_refuses_a_run_that_lost_its_lease(world, monkeypatch, change):
    from backend.core.runtime import RunDeadlineExceeded, RunLeaseLost
    from backend.modules.ontology.projection.materialization_progress import (
        MaterializationCancelled,
    )

    w = world
    with _worker(w, monkeypatch) as worker:
        _authority(w)
        _change_run(
            w,
            worker.binding,
            {
                "replaced": "lease_token=gen_random_uuid()",
                "cancelled": "cancel_requested_at=now()",
                "expired": "lease_expires_at=now()-interval '1 second'",
                "deadline": "deadline_at=now()-interval '1 second'",
            }[change],
        )
        expected = {
            "cancelled": MaterializationCancelled,
            "deadline": RunDeadlineExceeded,
        }.get(change, RunLeaseLost)
        with pytest.raises(expected):
            _side_write(w, worker)
        assert (
            _count(
                w, "SELECT id FROM entities WHERE project_id=:p AND canonical_name='Side written'"
            )()
            == []
        )


def test_fenced_side_session_refuses_another_runs_binding(world, monkeypatch):
    w = world
    with _worker(w, monkeypatch) as worker:
        _authority(w)
        with pytest.raises(PermissionError, match="no saved source binding"):
            _side_write(w, worker, run_id=uuid.uuid4())
        with pytest.raises(PermissionError, match="no saved source binding"):
            _side_write(w, worker, lease_token=uuid.uuid4())


@pytest.mark.parametrize(
    ("when", "checkpoint"),
    [("before_entities", 3), ("after_entities", 4), ("mid_cleanup", 11), ("final", 18)],
)
def test_claimed_worker_that_loses_its_lease_between_checkpoints_cannot_publish(
    world, monkeypatch, when, checkpoint
):
    """Replace the lease right after a real checkpoint commit; nothing later may publish.

    A reclaim can only commit while the worker holds no row lock on its run,
    which is exactly the instant after a fenced checkpoint commit. The worker
    makes 18 such commits for this table; each case names the one that loses.
    """
    from backend.core.runtime import RunLeaseLost
    from backend.modules.events import bus
    from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
        _complete_queued_materialization,
    )

    w = world
    durable = (
        "SELECT (SELECT count(*) FROM entities WHERE project_id=:p),"
        "(SELECT count(*) FROM entity_tabular_contributions WHERE project_id=:p),"
        "(SELECT count(*) FROM entity_relationships WHERE project_id=:p)"
    )
    replaced: dict[str, Any] = {}

    def replace_lease(run_id: uuid.UUID) -> None:
        with w.owner_engine.begin() as connection:
            replaced["token"] = connection.execute(
                text(
                    "UPDATE tabular_ontology_materialization_runs "
                    "SET lease_token=gen_random_uuid() WHERE id=:id RETURNING lease_token"
                ),
                {"id": run_id},
            ).scalar_one()
            replaced["durable"] = connection.execute(text(durable), {"p": w.f.project}).all()

    class Lease:
        run_id: uuid.UUID

        def check(self) -> None:
            return None

        def prepare_terminalization(self) -> None:
            return None

    lease = Lease()
    real_flush = bus.flush_deferred_dispatch
    calls = {"count": 0}
    # Checkpoint 1 stores the mapping digest and 2 the runtime plan; 3 precedes the entity
    # inserts and 4 follows them.
    target = checkpoint

    def flush_after_checkpoint():
        calls["count"] += 1
        if calls["count"] == target:
            replace_lease(lease.run_id)
        return real_flush()

    monkeypatch.setattr(bus, "flush_deferred_dispatch", flush_after_checkpoint)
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
            run_id = lease.run_id = run.id
            with pytest.raises(RunLeaseLost):
                _complete_queued_materialization(
                    session, run.id, lambda: Session(w.owner_engine), monkeypatch, lease=lease
                )
        assert replaced, "the lease was never replaced; the checkpoint did not run"
        with Session(w.owner_engine) as session:
            saved = session.execute(
                text(
                    "SELECT status,lease_token,completed_at FROM "
                    "tabular_ontology_materialization_runs WHERE id=:id"
                ),
                {"id": run_id},
            ).one()
            assert saved.status == "running" and saved.completed_at is None
            assert saved.lease_token == replaced["token"]
            assert session.execute(text(durable), {"p": w.f.project}).all() == replaced["durable"]
        names = _values(w, mapping_id)
        assert names == ({} if when == "before_entities" else {n: n for n in "abcdefghij"}), when


def test_entity_projection_column_refresh_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.entities import (
        bulk_update_tabular_entity_projection_columns,
    )

    w = world
    with _worker(w, monkeypatch, review_status=True) as worker:

        def write(current: Session) -> None:
            bulk_update_tabular_entity_projection_columns(
                current, entity_ids={worker.people[0]}, projection_envelope=_envelope(w, worker)
            )

        _refused_then_admitted(
            w,
            worker.session,
            write,
            _count(w, "SELECT review_status FROM entities WHERE id=:id", id=worker.people[0]),
        )


def test_relationship_projection_column_refresh_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.relationships import (
        _bulk_update_relationship_projection_columns,
    )

    w = world
    with _worker(w, monkeypatch, review_status=True) as worker:

        def write(current: Session) -> None:
            _bulk_update_relationship_projection_columns(
                current,
                tenant_id=w.f.tenant,
                relationship_ids={worker.relationship_id},
                projection_envelope=_envelope(w, worker),
            )

        _refused_then_admitted(
            w,
            worker.session,
            write,
            _count(
                w,
                "SELECT review_status FROM entity_relationships WHERE id=:id",
                id=worker.relationship_id,
            ),
        )


def test_a_rerun_leaves_an_unchanged_relationship_untouched(world, monkeypatch):
    """A new run id alone is not a change: the edge is not rewritten or re-checked."""
    from backend.modules.ontology.tabular_mapping.materialization.relationships import (
        _bulk_update_relationship_projection_columns,
    )

    w = world
    _authority(w)
    edge = "SELECT projection_run_id, updated_at FROM entity_relationships WHERE id=:id"
    queued = (
        "SELECT count(*) FROM access_work WHERE kind='record' "
        "AND asset_kind='relationship' AND target_id=:id"
    )
    with _worker(w, monkeypatch, review_status=True) as worker:

        def write(envelope) -> None:
            _bulk_update_relationship_projection_columns(
                worker.session,
                tenant_id=w.f.tenant,
                relationship_ids={worker.relationship_id},
                projection_envelope=envelope,
            )
            worker.session.commit()

        first = _envelope(w, worker)
        write(first)
        written = _count(w, edge, id=str(worker.relationship_id))()
        assert written[0][0] == first.run_id
        with Session(w.owner_engine) as session:
            session.execute(
                text("DELETE FROM access_work WHERE kind='record' AND target_id=:id"),
                {"id": str(worker.relationship_id)},
            )
            session.commit()

        write(_envelope(w, worker))

        assert _count(w, edge, id=str(worker.relationship_id))() == written
        assert _count(w, queued, id=str(worker.relationship_id))() == [(0,)]


def test_existing_entity_set_based_update_needs_authority(world, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
        persist_existing_tabular_entity_updates,
    )

    w = world
    with _worker(w, monkeypatch) as worker:

        def write(current: Session) -> None:
            person = current.get(Entity, worker.people[0])
            assert person is not None
            changed = persist_existing_tabular_entity_updates(
                current,
                values=[
                    {
                        "id": person.id,
                        "project_id": w.f.project,
                        "tenant_id": w.f.tenant,
                        "updated_at": utcnow(),
                        "entity_type": "person",
                        "canonical_name": person.canonical_name,
                        "properties": {"team_id": "moved"},
                        "context_summary": "",
                        "source_mapping_id": None,
                        "source_identity_key": None,
                        "projection_run_id": None,
                        "source_asset_kind": None,
                        "source_asset_id": None,
                        "source_materialization_id": None,
                        "source_locator": None,
                        "output_locator": None,
                        "projector_id": None,
                        "write_scope": None,
                        "confidence": None,
                        "review_status": "accepted",
                        "project_branch_id": None,
                    }
                ],
            )
            assert changed == {person.id}

        _refused_then_admitted(
            w,
            worker.session,
            write,
            _count(w, "SELECT properties::text FROM entities WHERE id=:id", id=worker.people[0]),
        )
