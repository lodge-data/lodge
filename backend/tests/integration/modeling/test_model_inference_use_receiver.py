"""Real provider handoffs reject incomplete evidence and stale attempt identities."""

import copy
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.base import utcnow
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference, runner_inference, serving_intents
from backend.modules.modeling.errors import ModelInferenceError
from backend.tests.integration.access.test_model_serving_access import _admit, _provider
from backend.tests.integration.access.test_model_serving_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_serving_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_serving_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_serving_access import storage as storage
from backend.tests.integration.access.test_model_serving_access import world as world
from backend.tests.integration.modeling.test_model_inference_use_fences import _saved_floor
from backend.tests.integration.modeling.test_model_serving_schema_custody import _column_marking
from backend.tests.integration.modeling.test_runner_inference import _case
from backend.tests.integration.modeling.test_runner_inference_input_evidence import _waiting
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.tests.support.model_serving_access import serving_case

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("world", ["native"], indirect=True)
@pytest.mark.parametrize(
    "violation",
    [
        "missing_read",
        "null_export",
        "missing_identity",
        "routing_change",
        "cancel",
        "terminal",
        "actor",
        "deadline",
    ],
)
def test_actual_azure_handoff_cannot_capture_incomplete_or_inactive_request(
    world, monkeypatch, violation
):
    with serving_case(world, monkeypatch) as case:
        calls = _provider(monkeypatch, case)
        request_id = _admit(world, case, key=f"receiver-{violation}")
        before = _saved_floor(world, request_id)
        actual = serving_intents._command
        refused = []

        def corrupt_handoff(session, subject, command, *, data=None, **kwargs):
            if command != "capture_use":
                return actual(session, subject, command, data=data, **kwargs)
            data = copy.deepcopy(data)
            if violation == "missing_read":
                del data["read_tuples"]
            elif violation == "null_export":
                data["export_tuples"] = None
            elif violation == "missing_identity":
                del data["capture_use"]["deployment_id"]
            elif violation == "routing_change":
                subject.routing_state = {**subject.routing_state, "phase": "waiting"}
            elif violation == "cancel":
                subject.routing_state = {
                    **subject.routing_state,
                    "cancel_requested_at": utcnow().isoformat(),
                }
            elif violation == "terminal":
                subject.completed_at = utcnow()
            elif violation == "deadline":
                subject.started_at = utcnow() - timedelta(hours=1)
            session.flush()

            def execute():
                try:
                    return actual(session, subject, command, data=data, **kwargs)
                except HTTPException as exc:
                    refused.append(exc.status_code)
                    raise

            if violation == "actor":
                with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
                    return execute()
            return execute()

        monkeypatch.setattr(serving_intents, "_command", corrupt_handoff)
        with world.as_viewer(), pytest.raises(ModelInferenceError):
            inference.execute_inference(request_id)
        assert refused == [403]
        calls.assert_not_called()
        assert _saved_floor(world, request_id) == before


@pytest.mark.parametrize("violation", ["changed_lease", "expired_lease"])
def test_actual_runner_claim_returns_no_plaintext_for_stale_lease_capture(
    db_session, project, admin_user, monkeypatch, model_actor, violation
):
    _, request, runner, capability, _, sessions = _case(
        db_session, project, admin_user, monkeypatch
    )
    _waiting(db_session, request, capability)
    actual = serving_intents._command
    refused = []

    def corrupt_lease(session, subject, command, *, data=None, **kwargs):
        if command == "capture_use":
            data = copy.deepcopy(data)
            if violation == "changed_lease":
                data["capture_use"]["routing_state"]["lease_token_sha256"] = "0" * 64
            else:
                subject.routing_state = {
                    **subject.routing_state,
                    "lease_expires_at": (utcnow() - timedelta(seconds=1)).isoformat(),
                }
                session.flush()
                data["capture_use"]["routing_state"] = copy.deepcopy(subject.routing_state)
            try:
                return actual(session, subject, command, data=data, **kwargs)
            except HTTPException as exc:
                refused.append(exc.status_code)
                raise
        return actual(session, subject, command, data=data, **kwargs)

    monkeypatch.setattr(serving_intents, "_command", corrupt_lease)
    with pytest.raises(HTTPException) as denied:
        runner_inference.claim_inference(sessions, runner, [capability])
    assert denied.value.status_code == 403 and refused == [403]


@pytest.mark.parametrize("world", ["native"], indirect=True)
def test_completed_request_refuses_use_capture_without_tainting_its_saved_floor(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        calls = _provider(monkeypatch, case)
        request_id = _admit(world, case)
        with world.as_viewer():
            inference.execute_inference(request_id)
        before = _saved_floor(world, request_id)
        _column_marking(world, enabled=True)
        world.grant(world.f.first, world.f.second, world.f.marking)
        with world.as_viewer() as reader:
            request = reader.session.get(ModelInferenceRequest, request_id)
            assert request.status == "succeeded"
            with pytest.raises(HTTPException) as denied:
                with serving_intents.inference_use_scope(reader.session, request):
                    pytest.fail("Completed requests cannot disclose another inference input")
            assert denied.value.status_code == 403
        calls.assert_called_once()
        assert _saved_floor(world, request_id) == before


@pytest.mark.parametrize("world", ["native"], indirect=True)
def test_unknown_legacy_schema_cannot_be_claimed_schema_free_with_nonempty_markings(
    world, monkeypatch
):
    with serving_case(world, monkeypatch, managed=True) as case:
        actual = serving_intents._command

        def legacy_register(session, subject, command, *, data=None, **kwargs):
            if command == "register":
                data = {
                    key: value
                    for key, value in data.items()
                    if key not in {"schema_markings", "has_schema_inputs"}
                }
            return actual(session, subject, command, data=data, **kwargs)

        monkeypatch.setattr(serving_intents, "_command", legacy_register)
        request_id = _admit(world, case)
        before = _saved_floor(world, request_id)
        assert before[2] is None
        world.grant(world.f.first, world.f.second, world.f.marking)
        with world.as_viewer() as reader:
            request = reader.session.get(ModelInferenceRequest, request_id)
            assert (
                serving_intents.require_serving_intent(reader.session, request)["has_schema_inputs"]
                is False
            )
            with pytest.raises(HTTPException) as denied:
                actual(
                    reader.session,
                    request,
                    "require",
                    data={
                        "schema_markings": [str(world.f.marking)],
                        "has_schema_inputs": False,
                    },
                )
            assert denied.value.status_code == 409
        assert _saved_floor(world, request_id) == before
