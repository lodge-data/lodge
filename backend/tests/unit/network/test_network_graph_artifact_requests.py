"""Pure contracts for the graph artifact request queue."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.core.network.projections.binary import requests
from backend.core.ontology.branch_scope import selected_branch_scope


@pytest.fixture(autouse=True)
def _unrestricted_artifact_identity(monkeypatch):
    """Queue unit tests isolate source authority, which has runtime-role coverage."""
    monkeypatch.setattr(requests, "request_access_spec", lambda _session, _projection: {})


def test_prune_is_bounded_and_preserves_newest_audit_rows(monkeypatch) -> None:
    rows = [
        SimpleNamespace(id=uuid.uuid4()),
        SimpleNamespace(id=uuid.uuid4()),
        SimpleNamespace(id=uuid.uuid4()),
    ]
    deleted = []
    removed_partitions = []

    class Result:
        def all(self):
            return rows

    class Session:
        def get(self, _model, _id):
            return None

        def exec(self, statement):
            assert statement._limit_clause.value == 3
            return Result()

        def delete(self, row):
            deleted.append(row)

    monkeypatch.setattr(
        requests,
        "remove_partition_key",
        lambda _session, _spec, key: removed_partitions.append(key),
    )
    result = requests.prune_network_graph_artifact_requests(
        Session(),
        projection_id=uuid.uuid4(),
        current_signature="current",
        terminal_before=datetime.now(timezone.utc),
        keep_terminal=1,
        batch_size=2,
    )

    assert result == 2
    assert deleted == rows[1:]
    assert removed_partitions == [str(row.id) for row in rows[1:]]


def test_enqueue_deduplication_isolated_by_main_and_branch_scope(monkeypatch) -> None:
    class Insert:
        conflict_targets = []

        def values(self, **values):
            self.payload = values
            return self

        def on_conflict_do_nothing(self, **kwargs):
            self.conflict_targets.append(tuple(kwargs["index_elements"]))
            return self

        def returning(self, *_columns):
            return self

    class Result:
        def __init__(self, value):
            self.value = value

        def scalar_one_or_none(self):
            return self.value

        def one_or_none(self):
            return self.value

    class Session:
        def __init__(self):
            self.rows = {}
            self.last_key = None

        def execute(self, statement):
            key = (statement.payload["dedupe_key"], statement.payload["scope_key"])
            self.last_key = key
            if key in self.rows:
                return Result(None)
            row = SimpleNamespace(
                id=statement.payload["id"],
                project_branch_id=statement.payload["project_branch_id"],
                status="queued",
            )
            self.rows[key] = row
            return Result(row.id)

        def get(self, _model, row_id):
            return next(row for row in self.rows.values() if row.id == row_id)

        def exec(self, _statement):
            params = _statement.compile().params
            assert self.last_key[1] in params.values()
            return Result(self.rows[self.last_key])

    session = Session()
    partition_keys = []
    queued = []
    monkeypatch.setattr(requests, "pg_insert", lambda _model: Insert())
    monkeypatch.setattr(
        requests,
        "add_partition_key",
        lambda _session, _spec, key: partition_keys.append(key),
    )
    monkeypatch.setattr(
        requests,
        "enqueue_asset_execution",
        lambda _session, _asset_key, **kwargs: queued.append(kwargs),
    )
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    projection = SimpleNamespace(
        id=uuid.uuid4(),
        graph_signature="graph-signature",
    )

    def enqueue(scope):
        with selected_branch_scope(scope):
            return requests.enqueue_network_graph_artifact_request(
                session,
                project=project,
                projection=projection,
                variant="overview",
                include_labels=False,
                color_property=None,
                space="projection",
                max_nodes=None,
                max_edges=None,
                bbox=None,
                filters=None,
            )

    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()
    main_first = enqueue(None)
    main_second = enqueue(None)
    branch_a_first = enqueue(branch_a)
    branch_a_second = enqueue(branch_a)
    branch_b_first = enqueue(branch_b)

    assert main_first.id == main_second.id
    assert branch_a_first.id == branch_a_second.id
    assert len({main_first.id, branch_a_first.id, branch_b_first.id}) == 3
    assert [row.project_branch_id for row in session.rows.values()] == [None, branch_a, branch_b]
    assert len(partition_keys) == len(queued) == 3
    assert Insert.conflict_targets == [
        ("dedupe_key", "scope_key"),
        ("dedupe_key", "scope_key"),
        ("dedupe_key", "scope_key"),
        ("dedupe_key", "scope_key"),
        ("dedupe_key", "scope_key"),
    ]


def _succeeded_row(finished_at):
    row = SimpleNamespace(
        id=uuid.uuid4(),
        status=requests.NetworkGraphArtifactRequestStatus.SUCCEEDED,
        finished_at=finished_at,
        requeued=False,
    )

    def mark_queued():
        row.requeued = True
        row.status = requests.NetworkGraphArtifactRequestStatus.QUEUED

    row.mark_queued = mark_queued
    return row


def _enqueue_existing(monkeypatch, row, **kwargs):
    class Insert:
        def values(self, **_values):
            return self

        def on_conflict_do_nothing(self, **_kwargs):
            return self

        def returning(self, *_columns):
            return self

    class Result:
        def __init__(self, value):
            self.value = value

        def scalar_one_or_none(self):
            return self.value

        def one_or_none(self):
            return self.value

    class Session:
        def execute(self, _statement):
            return Result(None)  # the dedupe key already exists

        def exec(self, _statement):
            return Result(row)

    queued = []
    monkeypatch.setattr(requests, "pg_insert", lambda _model: Insert())
    monkeypatch.setattr(requests, "_stored_output_is_current", lambda _request: True)
    monkeypatch.setattr(
        requests,
        "enqueue_asset_execution",
        lambda _session, _asset_key, **kw: queued.append(kw),
    )
    requests.enqueue_network_graph_artifact_request(
        Session(),
        project=SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4()),
        projection=SimpleNamespace(id=uuid.uuid4(), graph_signature="graph-signature"),
        variant="window",
        include_labels=True,
        color_property=None,
        space="lnglat",
        max_nodes=100,
        max_edges=200,
        bbox=(-180.0, -90.0, 180.0, 90.0),
        filters=None,
        **kwargs,
    )
    return queued


def test_a_succeeded_request_the_lookup_missed_is_rebuilt(monkeypatch) -> None:
    """The output of a succeeded row can be retired (another view's geo
    placement refresh, the metadata entry cap) with the blob still stored and
    the graph signature unchanged. A caller that just missed the lookup gets a
    rebuild instead of a row that reports success forever."""

    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    row = _succeeded_row(old)
    queued = _enqueue_existing(monkeypatch, row, output_unregistered=True)
    assert row.requeued and len(queued) == 1

    # Callers that did not miss (public delivery serves the row itself) keep it.
    row = _succeeded_row(old)
    assert _enqueue_existing(monkeypatch, row) == [] and not row.requeued


def test_a_just_built_output_is_not_rebuilt_on_every_poll(monkeypatch) -> None:
    row = _succeeded_row(datetime.now(timezone.utc) - timedelta(seconds=2))
    assert _enqueue_existing(monkeypatch, row, output_unregistered=True) == []
    assert not row.requeued
