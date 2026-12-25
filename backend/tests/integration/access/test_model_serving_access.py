"""Live inference and saved predictions preserve the exact original input floor."""

import hashlib
import json
import time
import uuid
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference, inference_response
from backend.modules.modeling.inference_response import read_saved_response
from backend.modules.modeling.serving_intents import register_intent, require_serving_intent
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.tests.integration.access.test_model_snapshot_access import _worker
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.model_serving_access import serving_case

pytestmark = pytest.mark.integration


def _provider(monkeypatch, case, *, during=None):
    calls = Mock()

    class Client:
        def __init__(self, _):
            pass

        def predict(self, **kwargs):
            calls(kwargs)
            if during:
                during()
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(case.deployment),
                "model_version_id": str(case.version),
                "predictions": [{"prediction": "Original protected score 10"}],
                "telemetry": {"cold_start": True, "model_load_ms": 12, "inference_ms": 3},
            }, "provider-request"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
    return calls


def _admit(world, case, *, key="prediction", targets=None, operation_run_id=None):
    with world.as_viewer() as reader:
        admitted = inference.admit_inference(
            reader.session,
            deployment_id=case.deployment,
            actor_id=uuid.UUID(case.user.user_id),
            idempotency_key=key,
            rows=[{"value": 42.5}],
            output_targets=targets,
            operation_run_id=operation_run_id,
        )
        reader.session.commit()
        return admitted.request_id


def test_live_result_and_replay_keep_original_floor(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        calls = _provider(monkeypatch, case)
        request_id = _admit(world, case)
        with world.as_viewer():
            response = inference.execute_inference(request_id)
        assert response.predictions == [{"prediction": "Original protected score 10"}]
        assert response.accrued_cost_microusd > 0
        with world.as_viewer() as reader:
            request = reader.session.get(ModelInferenceRequest, request_id)
            assert read_saved_response(reader.session, request).predictions == response.predictions
        world.grant()
        reads = Mock(wraps=get_object_storage().get)
        monkeypatch.setattr(
            inference_response,
            "get_object_storage",
            lambda: type("Store", (), {"get": staticmethod(reads)})(),
        )
        with world.as_viewer() as reader:
            request = reader.session.get(ModelInferenceRequest, request_id)
            with pytest.raises(HTTPException) as denied:
                read_saved_response(reader.session, request)
            assert denied.value.status_code == 403
            with pytest.raises(HTTPException) as replay_denied:
                inference.admit_inference(
                    reader.session,
                    deployment_id=case.deployment,
                    actor_id=uuid.UUID(case.user.user_id),
                    idempotency_key="prediction",
                    rows=[{"value": 42.5}],
                )
            assert replay_denied.value.status_code == 403
        reads.assert_not_called()
        assert calls.call_count == 1


def test_worker_revocation_blocks_provider_and_persists_terminal_failure(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        calls = _provider(monkeypatch, case)
        request_id = _admit(world, case)
        world.grant()
        with _worker(monkeypatch, world), pytest.raises(inference.ModelInferenceError) as denied:
            inference.execute_inference(request_id)
        assert denied.value.status_code == 403
        calls.assert_not_called()
        with Session(world.owner_engine) as owner:
            request = owner.get(ModelInferenceRequest, request_id)
            assert request.status == "failed"
            assert request.accrued_cost_microusd == 0
            assert request.terminal_error_code == "model_inputs_restricted"


def test_provider_completion_during_revocation_is_billed_without_disclosure(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        calls = _provider(monkeypatch, case, during=world.grant)
        request_id = _admit(world, case)
        with world.as_viewer(), pytest.raises(inference.ModelInferenceError) as denied:
            inference.execute_inference(request_id)
        assert denied.value.status_code == 403
        assert calls.call_count == 1
        with Session(world.owner_engine) as owner:
            request = owner.get(ModelInferenceRequest, request_id)
            assert request.status == "succeeded"
            assert request.output_object_key and request.accrued_cost_microusd > 0


@pytest.mark.parametrize("provider_error", [True, False])
def test_provider_failure_rechecks_access_without_losing_evidence(
    world, monkeypatch, provider_error
):
    from backend.modules.modeling.azure_container_apps import AzureInferenceRequestError

    with serving_case(world, monkeypatch) as case:
        complete = b"Original protected provider failure " + b"x" * 10000

        def fail_after_revocation():
            world.grant()
            if provider_error:
                raise AzureInferenceRequestError(503, complete)
            raise RuntimeError(complete.decode())

        calls = _provider(monkeypatch, case, during=fail_after_revocation)
        request_id = _admit(world, case)
        with world.as_viewer(), pytest.raises(inference.ModelInferenceError) as denied:
            inference.execute_inference(request_id)
        assert denied.value.status_code == 403
        assert "Original protected" not in str(denied.value)
        assert calls.call_count == 1
        with Session(world.owner_engine) as owner:
            request = owner.get(ModelInferenceRequest, request_id)
            assert request.status == "failed" and request.accrued_cost_microusd > 0
            with project_storage_scope(world.f.tenant, world.f.project):
                stored = get_object_storage().get(request.output_object_key)
            assert stored == (
                complete
                if provider_error
                else inference._canonical_json({"error": complete.decode()})
            )
            assert request.output_size_bytes == len(stored)


def test_internal_inference_uses_authenticated_person_and_rejects_spoofed_actor(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        with world.as_viewer() as reader:
            admitted = inference.admit_inference(
                reader.session,
                deployment_id=case.deployment,
                actor_id=None,
                idempotency_key="internal",
                rows=[{"value": 42.5}],
            )
            reader.session.commit()
            request = reader.session.get(ModelInferenceRequest, admitted.request_id)
            assert request.requested_by == uuid.UUID(case.user.user_id)
            writes = Mock()
            monkeypatch.setattr(inference, "get_object_storage", writes)
            with pytest.raises(HTTPException) as denied:
                inference.admit_inference(
                    reader.session,
                    deployment_id=case.deployment,
                    actor_id=uuid.uuid4(),
                    idempotency_key="spoofed",
                    rows=[{"value": 42.5}],
                )
            assert denied.value.status_code == 403
            writes.assert_not_called()


def test_saved_response_rechecks_after_storage_read(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        _provider(monkeypatch, case)
        request_id = _admit(world, case)
        with world.as_viewer():
            inference.execute_inference(request_id)
        actual = get_object_storage()

        def revoked_during_read(key):
            payload = actual.get(key)
            world.grant()
            return payload

        monkeypatch.setattr(
            inference_response,
            "get_object_storage",
            lambda: type("Store", (), {"get": staticmethod(revoked_during_read)})(),
        )
        with world.as_viewer() as reader, pytest.raises(HTTPException) as denied:
            read_saved_response(
                reader.session, reader.session.get(ModelInferenceRequest, request_id)
            )
        assert denied.value.status_code == 403


def test_unsigned_or_changed_worker_intent_cannot_restore_authority(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        request_id = _admit(world, case)
        with Session(world.owner_engine) as owner:
            owner.execute(
                text("UPDATE model_inference_requests SET input_sha256=:sha WHERE id=:id"),
                {"sha": "f" * 64, "id": request_id},
            )
            owner.commit()
            request = owner.get(ModelInferenceRequest, request_id)
            with _worker(monkeypatch, world), pytest.raises(HTTPException) as denied:
                require_serving_intent(owner, request)
            assert denied.value.status_code == 403
            owner.execute(
                text("DELETE FROM lodge_private.model_serving_intents WHERE subject_id=:id"),
                {"id": request_id},
            )
            owner.commit()
            with _worker(monkeypatch, world), pytest.raises(HTTPException) as unknown:
                require_serving_intent(owner, request)
            assert unknown.value.status_code == 409
        with world.as_viewer() as reader, pytest.raises(HTTPException) as recapture:
            register_intent(reader.session, reader.session.get(ModelInferenceRequest, request_id))
        assert recapture.value.status_code == 409


def test_completed_output_pointer_cannot_be_swapped_for_other_stored_bytes(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        _provider(monkeypatch, case)
        request_id = _admit(world, case)
        with world.as_viewer():
            inference.execute_inference(request_id)
        other = json.dumps(
            {"predictions": [{"prediction": "Other stored secret"}], "telemetry": {}}
        ).encode()
        with project_storage_scope(world.f.tenant, world.f.project):
            get_object_storage().put("other-private-result", other)
        with world.owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE model_inference_requests SET output_object_key='other-private-result', "
                    "output_sha256=:sha WHERE id=:id"
                ),
                {"sha": hashlib.sha256(other).hexdigest(), "id": request_id},
            )
        reads = Mock(wraps=get_object_storage().get)
        monkeypatch.setattr(
            inference_response,
            "get_object_storage",
            lambda: type("Store", (), {"get": staticmethod(reads)})(),
        )
        with world.as_viewer() as reader, pytest.raises(HTTPException) as denied:
            read_saved_response(
                reader.session, reader.session.get(ModelInferenceRequest, request_id)
            )
        assert denied.value.status_code == 403
        reads.assert_not_called()


def test_raw_sql_cannot_mint_serving_evidence_or_read_private_ledger(world, monkeypatch):
    with serving_case(world, monkeypatch) as case:
        request_id = _admit(world, case)
        with world.as_viewer() as reader:
            proof = {
                "v": 1,
                "aud": "lodge-db:model-serving-intent",
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
                "nonce": str(uuid.uuid4()),
                "command": "require",
                "kind": "inference",
                "id": str(request_id),
                "actor": case.user.user_id,
                "reader_kind": "user",
                "worker": False,
                "tenant": str(world.f.tenant),
                "branch": None,
                "data_sha256": None,
                "transaction": reader.session.scalar(text("SELECT pg_current_xact_id()::text")),
                "backend": reader.session.scalar(text("SELECT pg_backend_pid()")),
            }
            with pytest.raises(DBAPIError) as denied, reader.session.begin_nested():
                reader.session.execute(
                    text("SELECT lodge_model_serving_intent(:p,:s,NULL)"),
                    {"p": json.dumps(proof), "s": "0" * 64},
                )
            assert denied.value.orig.pgcode == "42501"
    with world.as_viewer() as reader:
        for sql, parameters in (
            ("SELECT lodge_model_serving_intent(:p,:s,NULL)", {"p": "{}", "s": "0" * 64}),
            ("SELECT * FROM lodge_private.model_serving_intents", {}),
        ):
            with pytest.raises(DBAPIError) as denied, reader.session.begin_nested():
                reader.session.execute(text(sql), parameters)
            assert denied.value.orig.pgcode == "42501"


@pytest.mark.parametrize("changed", ["training_kind", "role"])
def test_serving_intent_binds_the_managed_runtime_contract(world, monkeypatch, changed):
    from backend.models.modeling.serving import ModelDeployment

    with serving_case(world, monkeypatch, managed=True) as case:
        column, value = (
            ("training_spec", '{"kind":"other"}')
            if changed == "training_kind"
            else ("release_policy", '{"resolution_scorer":{"enabled":true}}')
        )
        with world.owner_engine.begin() as connection:
            connection.execute(
                text(f"UPDATE model_assets SET {column}=CAST(:v AS jsonb) WHERE id=:id"),
                {"v": value, "id": case.model},
            )
        with world.as_viewer() as reader, pytest.raises(HTTPException) as denied:
            require_serving_intent(
                reader.session, reader.session.get(ModelDeployment, case.deployment)
            )
        assert denied.value.status_code == 403
