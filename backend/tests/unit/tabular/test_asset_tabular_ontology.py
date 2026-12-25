from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_graph.assets import tabular_ontology as tabular_asset
from backend.modules.asset_graph.assets.tabular_ontology import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
    materialize_tabular_ontology,
)
from backend.modules.asset_graph.dispatch import sensors as sensor_dispatch
from backend.modules.asset_graph.runtime.runner import RunContext


class _FakeSession:
    def __init__(self, mapping: object, datatable: object | None = None) -> None:
        self.mapping = mapping
        self.datatable = datatable
        self.info: dict[str, object] = {}

    def get(self, model: object, _id: uuid.UUID) -> object | None:
        if model is TabularOntologyMapping:
            return self.mapping
        if model is DataTable:
            return self.datatable
        raise AssertionError("superseded mappings should not load a DataTable")


def test_superseded_tabular_ontology_mapping_is_noop() -> None:
    mapping_id = uuid.uuid4()
    result = materialize_tabular_ontology(
        context=RunContext(
            session=_FakeSession(SimpleNamespace(id=mapping_id, status="superseded")),
            upstream={},
            now=datetime.now(timezone.utc),
            partition_key=str(mapping_id),
        )
    )

    assert result == {
        "status": "skipped",
        "reason": "mapping_superseded",
        "mapping_id": str(mapping_id),
    }


@pytest.mark.parametrize("status, expected", [("queued", True), ("completed", False)])
def test_automatic_asset_dispatches_only_new_queued_runs_after_commit(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    expected: bool,
) -> None:
    mapping_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    mapping = SimpleNamespace(
        id=mapping_id,
        datatable_id=datatable_id,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=None,
        status="active",
    )
    datatable = SimpleNamespace(id=datatable_id, project_id=project_id, tenant_id=tenant_id)
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_branch_id=None,
        status=status,
        row_count=1,
        entity_count=1,
        relationship_count=0,
        failed_row_count=0,
    )
    session = _FakeSession(mapping, datatable)
    def enqueue(*_args: object, **_kwargs: object) -> object:
        if status == "queued":
            session.info.setdefault(POST_COMMIT_MATERIALIZATION_DISPATCHES, set()).add(
                (run.id, run.project_branch_id)
            )
        return run

    monkeypatch.setattr(tabular_asset, "enqueue_materialization_run", enqueue)

    materialize_tabular_ontology(
        context=RunContext(
            session=session,
            upstream={},
            now=datetime.now(timezone.utc),
            partition_key=str(mapping_id),
        )
    )

    queued = session.info.get(POST_COMMIT_MATERIALIZATION_DISPATCHES, set())
    assert bool(queued) is expected


def test_committed_automatic_run_is_dispatched_once_with_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    session = SimpleNamespace(
        info={POST_COMMIT_MATERIALIZATION_DISPATCHES: {(run_id, branch_id)}}
    )
    dispatched: list[tuple[uuid.UUID, uuid.UUID | None]] = []
    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_run_kind.dispatch_materialization_run",
        lambda *, run_id, project_branch_id: dispatched.append((run_id, project_branch_id)),
    )

    sensor_dispatch._dispatch_committed_materializations(session)
    sensor_dispatch._dispatch_committed_materializations(session)

    assert dispatched == [(run_id, branch_id)]
    assert POST_COMMIT_MATERIALIZATION_DISPATCHES not in session.info


def test_failed_post_commit_broker_offer_leaves_durable_run_for_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid.uuid4()
    session = SimpleNamespace(
        info={POST_COMMIT_MATERIALIZATION_DISPATCHES: {(run_id, None)}}
    )

    def fail_dispatch(**_kwargs: object) -> None:
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(
        "backend.modules.ontology.projection.materialization_run_kind.dispatch_materialization_run",
        fail_dispatch,
    )

    sensor_dispatch._dispatch_committed_materializations(session)

    assert POST_COMMIT_MATERIALIZATION_DISPATCHES not in session.info
