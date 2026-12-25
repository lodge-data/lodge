"""Full source custody preserves the registered runner's rows-only wire protocol."""

import hashlib
import json
import uuid
from datetime import timedelta

import pytest

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.modules.modeling import inference, inference_routing, runner_inference
from backend.modules.modeling.runner_protocol import RunnerProtocolError
from backend.tests.integration.modeling.test_runner_inference import _case, _completion
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


def _refs(session, project):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="runner-input",
        canonical_name="Complete admitted runner input",
    )
    session.add(entity)
    session.commit()
    return [{"asset_kind": "entity", "asset_id": str(entity.id), "properties": []}]


def _waiting(session, request, capability):
    request.status = "running"
    request.started_at = utcnow()
    request.routing_state = {
        "phase": "waiting",
        "identity": capability.identity.model_dump(),
        "deadline": (utcnow() + timedelta(seconds=30)).isoformat(),
        "claim_deadline": (utcnow() + timedelta(seconds=5)).isoformat(),
    }
    session.add(request)
    session.commit()


@pytest.mark.parametrize("legacy", [False, True])
def test_claim_and_completion_keep_wire_rows_separate_from_full_input_custody(
    db_session, project, admin_user, monkeypatch, model_actor, legacy
):
    refs = None if legacy else _refs(db_session, project)
    _, request, runner, capability, storage, sessions = _case(
        db_session, project, admin_user, monkeypatch, source_refs=refs
    )
    claims = []

    def local(_seconds):
        claim = runner_inference.claim_inference(sessions, runner, [capability])
        assert claim is not None
        claims.append(claim)
        wire = inference._canonical_json({"rows": claim.rows})
        assert claim.input_sha256 == hashlib.sha256(wire).hexdigest()
        assert "source_refs" not in claim.model_dump()
        assert len(wire) <= capability.max_request_bytes
        assert (claim.input_sha256 == request.input_sha256) is legacy
        stale = _completion(claim)
        stale.lease_token = "old-claim-token"
        with pytest.raises(RunnerProtocolError, match="lease"):
            runner_inference.complete_inference(db_session, runner, request.id, stale)
        if legacy:
            # The exact pre-release claim stored no separate wire hash.
            request.routing_state = {
                key: value
                for key, value in request.routing_state.items()
                if key != "claimed_input_sha256"
            }
            db_session.add(request)
            db_session.commit()
        runner_inference.complete_inference(db_session, runner, request.id, _completion(claim))

    monkeypatch.setattr(inference_routing.time, "sleep", local)
    monkeypatch.setattr(
        inference, "AzureModelInferenceClient", lambda *_: pytest.fail("local path")
    )
    result = inference.execute_inference(request.id)
    assert result.predictions == [{"prediction": "local"}] and len(claims) == 1
    stored = json.loads(storage.get(request.input_object_key))
    assert stored == {"rows": claims[0].rows, **({"source_refs": refs} if refs is not None else {})}


def test_ref_custody_claim_rejects_modified_full_input_before_forwarding(
    db_session, project, admin_user, monkeypatch, model_actor
):
    refs = _refs(db_session, project)
    _, request, runner, capability, storage, sessions = _case(
        db_session, project, admin_user, monkeypatch, source_refs=refs
    )
    _waiting(db_session, request, capability)
    body = json.loads(storage.get(request.input_object_key))
    body["source_refs"][0]["asset_id"] = str(uuid.uuid4())
    storage.put(request.input_object_key, inference._canonical_json(body))
    with pytest.raises(RunnerProtocolError, match="failed verification"):
        runner_inference.claim_inference(sessions, runner, [capability])
    db_session.refresh(request)
    assert request.routing_state["phase"] == "waiting"


def test_completion_cannot_substitute_the_full_body_hash_for_the_exact_wire_claim(
    db_session, project, admin_user, monkeypatch, model_actor
):
    _, request, runner, capability, _, sessions = _case(
        db_session, project, admin_user, monkeypatch, source_refs=_refs(db_session, project)
    )
    _waiting(db_session, request, capability)
    claim = runner_inference.claim_inference(sessions, runner, [capability])
    body = _completion(claim)
    body.input_sha256 = request.input_sha256
    runner_inference.complete_inference(db_session, runner, request.id, body)
    db_session.refresh(request)
    assert request.routing_state["outcome"] == "failed"
