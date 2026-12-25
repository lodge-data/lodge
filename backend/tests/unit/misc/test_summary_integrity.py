"""A missing or stale integrity proof can never authorize a restricted read."""

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import pytest
from dramatiq.middleware import Shutdown, TimeLimitExceeded
from fastapi import HTTPException

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.timeseries import summary_integrity as integrity
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import summary_integrity as worker

pytestmark = pytest.mark.unit


def _proof(version="1.1"):
    return integrity.IntegrityProof(
        uuid4(), uuid4(), None, frozenset({"season"}), frozenset({uuid4()}), version
    )


def test_missing_proof_queues_once_then_refuses_until_complete(monkeypatch):
    proof = _proof()
    client = fakeredis.FakeRedis()
    queued = []
    monkeypatch.setattr(integrity, "current_integrity_proof", lambda *a, **k: proof)
    monkeypatch.setattr(integrity, "cache_client", lambda: client)
    monkeypatch.setattr(worker.verify_summary_integrity, "send", lambda *a: queued.append(a))
    kwargs = {
        "project_id": proof.project_id,
        "tenant_id": proof.tenant_id,
        "branch_id": None,
        "property_names": ["season"],
    }
    for _ in range(2):
        with pytest.raises(HTTPException) as rejected:
            integrity.require_integrity(None, **kwargs)
        assert rejected.value.detail["code"] == "summary_projection_warming"
    assert len(queued) == 1
    client.set(proof.key, "complete")
    assert integrity.require_integrity(None, **kwargs) == proof
    client.set(proof.key, "incomplete")
    with pytest.raises(ValueError, match="complete normalized"):
        integrity.require_integrity(None, **kwargs)


@pytest.mark.parametrize("changed", [False, True])
def test_worker_publishes_only_after_rechecking_the_version(client, monkeypatch, changed):
    proof = _proof()
    client.set(proof.lease_key, "token")
    result = SimpleNamespace(scalar_one=lambda: True)
    complete = SimpleNamespace(scalar_one=lambda: False)
    calls = iter([result, complete])
    session = SimpleNamespace(execute=lambda *a, **k: next(calls))
    versions = iter([proof.version, "changed" if changed else proof.version])
    monkeypatch.setattr(worker, "cache_client", lambda: client)
    monkeypatch.setattr(worker.runtime, "get_session", lambda: nullcontext(session))
    monkeypatch.setattr(worker, "integrity_version", lambda *a, **k: next(versions))
    worker.verify_summary_integrity.fn(
        str(proof.project_id),
        str(proof.tenant_id),
        None,
        ["season"],
        list(map(str, proof.mapping_ids)),
        proof.version,
        "token",
    )
    assert client.get(proof.key) == (None if changed else b"complete")


def test_proof_keys_isolate_projects_tenants_branches_properties_and_versions():
    proof = _proof()
    variants = [
        replace(proof, project_id=uuid4()),
        replace(proof, tenant_id=uuid4()),
        replace(proof, branch_id=uuid4()),
        replace(proof, property_names=frozenset({"team"})),
        replace(proof, mapping_ids=frozenset({uuid4()})),
        replace(proof, version="2.1"),
    ]
    assert len({proof.key, *(item.key for item in variants)}) == 7


@pytest.mark.parametrize("interruption", [Shutdown, TimeLimitExceeded])
def test_interrupted_worker_releases_lease_and_next_read_requeues(
    client, monkeypatch, interruption
):
    proof = _proof()
    queued = []
    monkeypatch.setattr(integrity, "current_integrity_proof", lambda *a, **k: proof)
    monkeypatch.setattr(integrity, "cache_client", lambda: client)
    monkeypatch.setattr(worker, "cache_client", lambda: client)
    monkeypatch.setattr(worker.verify_summary_integrity, "send", lambda *a: queued.append(a))

    def interrupted(*args, **kwargs):
        raise interruption()

    session = SimpleNamespace(execute=interrupted)
    monkeypatch.setattr(worker.runtime, "get_session", lambda: nullcontext(session))
    kwargs = {
        "project_id": proof.project_id,
        "tenant_id": proof.tenant_id,
        "branch_id": None,
        "property_names": ["season"],
    }
    with pytest.raises(HTTPException):
        integrity.require_integrity(None, **kwargs)
    assert len(queued) == 1
    with pytest.raises(interruption):
        worker.verify_summary_integrity.fn(*queued[0])
    assert client.get(proof.key) is None
    assert client.get(proof.lease_key) is None
    with pytest.raises(HTTPException):
        integrity.require_integrity(None, **kwargs)
    assert len(queued) == 2
    assert queued[0][-1] != queued[1][-1]


def test_interrupted_worker_does_not_release_a_successor_lease(client, monkeypatch):
    proof = _proof()
    token = "old-owner"
    client.set(proof.lease_key, token)
    monkeypatch.setattr(worker, "cache_client", lambda: client)

    def interrupted(*args, **kwargs):
        client.set(proof.lease_key, "successor")
        raise Shutdown()

    monkeypatch.setattr(
        worker.runtime, "get_session", lambda: nullcontext(SimpleNamespace(execute=interrupted))
    )
    with pytest.raises(Shutdown):
        worker.verify_summary_integrity.fn(
            str(proof.project_id),
            str(proof.tenant_id),
            None,
            ["season"],
            list(map(str, proof.mapping_ids)),
            proof.version,
            token,
        )
    assert client.get(proof.key) is None
    assert client.get(proof.lease_key) == b"successor"


@pytest.mark.parametrize("scoped", [False, True])
def test_worker_rejects_branch_argument_that_disagrees_with_queue_scope(monkeypatch, scoped):
    proof = _proof()
    broker_branch = uuid4() if scoped else None
    explicit_branch = uuid4()

    def no_cache():
        raise AssertionError("a mismatched route must not touch cache or data")

    monkeypatch.setattr(worker, "cache_client", no_cache)
    with selected_branch_scope(broker_branch), pytest.raises(
        ValueError, match="project branch route does not match queue context"
    ):
        worker.verify_summary_integrity.fn(
            str(proof.project_id),
            str(proof.tenant_id),
            str(explicit_branch),
            ["season"],
            list(map(str, proof.mapping_ids)),
            proof.version,
            "token",
        )


def test_worker_publishes_proof_in_the_matching_queue_branch(client, monkeypatch):
    proof = replace(_proof(), branch_id=uuid4())
    client.set(proof.lease_key, "token")
    results = iter([True, True, False])
    session = SimpleNamespace(
        execute=lambda *a, **k: SimpleNamespace(scalar_one=lambda: next(results))
    )
    monkeypatch.setattr(worker, "cache_client", lambda: client)
    monkeypatch.setattr(worker.runtime, "get_session", lambda: nullcontext(session))
    monkeypatch.setattr(worker, "project_branch_is_active", lambda *a: True)
    monkeypatch.setattr(worker, "integrity_version", lambda *a: proof.version)
    with selected_branch_scope(proof.branch_id):
        worker.verify_summary_integrity.fn(
            str(proof.project_id),
            str(proof.tenant_id),
            str(proof.branch_id),
            ["season"],
            list(map(str, proof.mapping_ids)),
            proof.version,
            "token",
        )
    assert client.get(proof.key) == b"complete"
