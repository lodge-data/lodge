"""Source proofs are scoped to a revision and fail closed on missing evidence."""

from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import pytest
import redis

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.timeseries import summary_subset_proof as proof
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext

pytestmark = pytest.mark.unit


def _context(prefix="revision-1"):
    return SummaryCacheContext(prefix, stable_prefix="shape", revision=prefix, open_inputs=True)


def test_proof_is_scoped_to_revision_and_branch(monkeypatch):
    client = fakeredis.FakeRedis()
    source = CohortSource(uuid4(), uuid4(), uuid4())
    monkeypatch.setattr(proof, "request_proof", lambda *_: None)
    proof.record_proof(client, _context(), [source])
    assert proof.source_uniqueness(client, _context())
    assert not proof.source_uniqueness(client, _context("revision-2"))
    with selected_branch_scope(uuid4()):
        assert not proof.source_uniqueness(client, _context())
    proof.record_proof(
        client, _context(), [source, CohortSource(uuid4(), uuid4(), source.owner_id)]
    )
    assert not proof.source_uniqueness(client, _context())


def test_read_failure_never_authorizes_reuse():
    client = SimpleNamespace(get=lambda *_: (_ for _ in ()).throw(redis.ConnectionError()))
    assert not proof.source_uniqueness(client, _context())


def test_backfill_rechecks_revision_before_publishing(monkeypatch):
    client = fakeredis.FakeRedis()
    context = _context()
    client.set(proof._key(context, "requested"), "1")
    parsed = {"request": SimpleNamespace(projection=None)}
    monkeypatch.setattr(proof, "anchor_owners_unique", lambda *_: True)
    monkeypatch.setattr(proof, "cache_context_for_descriptor", lambda *_: _context("changed"))
    proof.ensure_requested_proof(None, client, context, parsed, lambda **_: None)
    assert client.get(proof._key(context, "result")) is None
    monkeypatch.setattr(proof, "cache_context_for_descriptor", lambda *_: context)
    proof.ensure_requested_proof(None, client, context, parsed, lambda **_: None)
    assert client.get(proof._key(context, "result")) == b"unique"


def test_missing_proof_requests_one_background_refresh(monkeypatch):
    import json

    from backend.modules.ontology.timeseries import summary_projection

    client = fakeredis.FakeRedis()
    context = _context()
    descriptor = {"_shape_id": "shape"}
    client.set(summary_projection._descriptor_key("shape"), json.dumps(descriptor))
    queued = []

    def queue_once(item):
        if queued:
            return False
        queued.append(item)
        return True

    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", queue_once)
    proof.request_proof(client, context, "shape")
    proof.request_proof(client, context, "shape")
    assert queued == [descriptor]


def test_backfill_does_not_scan_without_demand_or_for_restricted_inputs(monkeypatch):
    client = fakeredis.FakeRedis()
    context = _context()
    parsed = {"request": SimpleNamespace(projection=None)}
    monkeypatch.setattr(
        proof,
        "anchor_owners_unique",
        lambda *_: pytest.fail("unrequested or restricted reads must not scan sources"),
    )
    proof.ensure_requested_proof(None, client, context, parsed, lambda **_: None)
    client.set(proof._key(context, "requested"), "1")
    restricted = SummaryCacheContext(context.prefix, revision=context.revision, open_inputs=False)
    proof.ensure_requested_proof(None, client, restricted, parsed, lambda **_: None)


@pytest.mark.parametrize("unique", [None, False])
def test_open_input_subset_never_loads_a_slice_without_a_positive_proof(monkeypatch, unique):
    from backend.modules.ontology.timeseries import summary_subset

    context = _context()
    request = SimpleNamespace(group_by=["team"], model_copy=lambda **_: object())
    read = SimpleNamespace(
        request=request, shape_dimensions={}, branch_id=None, group_filters={"team": ["a"]}
    )
    monkeypatch.setattr(summary_subset, "context_for_shape", lambda *_a, **_k: context)
    monkeypatch.setattr(summary_subset, "summary_shape_id", lambda *_: "shape")
    monkeypatch.setattr(summary_subset, "source_uniqueness", lambda *_: unique)
    monkeypatch.setattr(
        summary_subset.summary_slice_cache,
        "load",
        lambda *_: pytest.fail("a missing or negative source proof cannot disclose cached rows"),
    )
    result = summary_subset._serve_from(
        None,
        fakeredis.FakeRedis(),
        "shape",
        {"v": None, "p": ["team"], "f": {}},
        base=context,
        read=read,
        request_backfill=lambda *_: None,
    )
    assert result is None


@pytest.mark.parametrize(
    "current", [None, SummaryCacheContext("r2", revision="r2", open_inputs=True)]
)
def test_open_slice_refuses_access_or_revision_changes(monkeypatch, current):
    from fastapi import HTTPException

    from backend.modules.ontology.timeseries import summary_subset

    monkeypatch.setattr(
        summary_subset.summary_result_cache, "summary_cache_context", lambda *_a, **_k: current
    )
    read = SimpleNamespace(
        tenant_id=None,
        project_id=uuid4(),
        branch_id=None,
        property_names=frozenset({"team"}),
        request=object(),
        shape_dimensions={},
    )
    with pytest.raises(HTTPException) as rejected:
        summary_subset._require_current_open_inputs(None, _context(), read)
    assert rejected.value.status_code == 503
