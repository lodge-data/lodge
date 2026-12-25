"""Native M2 callbacks recheck capability and lifecycle state beyond request caches."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelServingProfile
from backend.models.projects.projects import Project
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    entity_embedder_from_blocking_config,
)
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize(
    "restriction",
    [
        {"granted_scopes": ["*"]},
        {"granted_project_ids": []},
        {"public_app_viewer": True},
        {"api_key_id": uuid.UUID("cccccccc-0000-4000-8000-000000000007")},
    ],
)
def test_signed_receipt_cannot_convert_a_restricted_current_caller_to_a_native_user(
    encoder_access, restriction
):
    f = encoder_access
    with (
        native_person(f.requester, caller=f.caller.model_copy(update=restriction)),
        Session(f.world.owner_engine) as owner,
        pytest.raises(HTTPException) as denied,
    ):
        entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            actor_id=f.requester,
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
    assert denied.value.status_code == 403


def _revoke(f, kind, role_id, capabilities):
    with Session(f.world.owner_engine) as owner:
        if kind == "capability":
            owner.execute(
                text("UPDATE role_definitions SET capabilities=CAST(:caps AS jsonb) WHERE id=:id"),
                {
                    "caps": json.dumps([cap for cap in capabilities if cap != "model.infer"]),
                    "id": role_id,
                },
            )
        elif kind in {"user", "password_reset"}:
            column, value = (
                ("is_active", False) if kind == "user" else ("force_password_change", True)
            )
            owner.execute(
                text(f"UPDATE users SET {column}=:value WHERE id=:id"),
                {"value": value, "id": f.requester},
            )
        elif kind == "deployment":
            owner.execute(
                text("UPDATE model_deployments SET status='stopped' WHERE id=:id"),
                {"id": f.case.deployment},
            )
        elif kind == "version":
            owner.execute(
                text("UPDATE model_versions SET state='retired' WHERE id=:id"),
                {"id": f.case.version},
            )
        elif kind == "release":
            owner.execute(
                text(
                    "UPDATE model_releases SET superseded_at=now() WHERE id="
                    "(SELECT model_release_id FROM model_deployments WHERE id=:id)"
                ),
                {"id": f.case.deployment},
            )
        elif kind == "profile":
            owner.execute(
                text(
                    "UPDATE model_serving_profiles SET enabled=false WHERE id="
                    "(SELECT serving_profile_id FROM model_deployments WHERE id=:id)"
                ),
                {"id": f.case.deployment},
            )
        else:
            owner.execute(
                text(
                    "UPDATE model_assets SET release_policy="
                    "jsonb_set(release_policy,'{entity_encoder,enabled}','false') "
                    "WHERE id=:id"
                ),
                {"id": f.case.model},
            )
        owner.commit()


@pytest.mark.parametrize(
    "revoked",
    [
        "capability",
        "user",
        "password_reset",
        "deployment",
        "version",
        "release",
        "profile",
        "encoder_role",
    ],
)
def test_repeated_native_callback_does_not_reuse_warm_permission_or_control_rows(
    encoder_access, monkeypatch, revoked
):
    f = encoder_access
    from backend.modules.modeling import inference

    with Session(f.world.owner_engine) as owner:
        role_id = owner.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
    calls = []

    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        authz_memo_scope(),
        Session(f.world.engine) as caller,
    ):
        project = caller.get(Project, f.world.f.project)
        cached_model = caller.get(ModelAsset, f.case.model)
        deployment = caller.get(ModelDeployment, f.case.deployment)
        version = caller.get(ModelVersion, f.case.version)
        release = caller.get(ModelRelease, deployment.model_release_id)
        profile = caller.get(ModelServingProfile, deployment.serving_profile_id)
        person = caller.get(User, f.requester)
        role = caller.get(RoleDefinition, role_id)
        capabilities = list(role.capabilities)
        permission = resolve_project_authz(caller, project.id, f.caller)
        assert permission.can("model.infer")

        def admission(reader, **_kwargs):
            assert reader is not caller
            assert_governed(reader)
            calls.append(reader)
            return SimpleNamespace(
                replay=SimpleNamespace(predictions=[{"embedding": [0.0] * 1024}]),
                request_id=uuid.uuid4(),
            )

        monkeypatch.setattr(inference, "admit_inference", admission)
        execute = Mock(side_effect=AssertionError("test cannot spend inference"))
        monkeypatch.setattr(inference, "execute_inference", execute)
        embed, _ = entity_embedder_from_blocking_config(
            f.config,
            session=caller,
            actor_id=f.requester,
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        draft = "This caller change must remain uncommitted"
        cached_model.description = draft
        assert embed(["first complete text"], source_refs=[f.input_ref]).vectors == [[0.0] * 1024]
        assert len(calls) == 1
        _revoke(f, revoked, role_id, capabilities)
        assert resolve_project_authz(caller, project.id, f.caller) is permission
        assert permission.can("model.infer")
        with pytest.raises((HTTPException, PermissionError)):
            embed(["second complete text"], source_refs=[f.input_ref])
        assert resolve_project_authz(caller, project.id, f.caller) is permission
        assert len(calls) == 1
        assert cached_model.description == draft
        assert caller.is_modified(cached_model)
        assert deployment.status == "ready" and version.state == "approved"
        assert release.superseded_at is None and profile.enabled and person.is_active
        assert "model.infer" in role.capabilities
        with Session(f.world.owner_engine) as owner:
            assert owner.get(ModelAsset, f.case.model).description != draft
        if revoked == "capability":
            with Session(f.world.engine) as reader:
                proof = require_version(reader, reader.get(ModelVersion, f.case.version))
                assert proof["read_tuples"]
        execute.assert_not_called()


@pytest.mark.parametrize("revoked", ["capability", "password_reset"])
def test_direct_execution_rechecks_infer_after_admission_with_a_warm_outer_memo(
    encoder_access, monkeypatch, revoked
):
    f = encoder_access
    from backend.modules.modeling import inference

    provider = Mock()

    class Client:
        def __init__(self, _config):
            pass

        def predict(self, **kwargs):
            provider()
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(f.case.deployment),
                "model_version_id": str(f.case.version),
                "predictions": [{"embedding": [0.0] * 1024}],
                "telemetry": {"cold_start": True, "model_load_ms": 0, "inference_ms": 0},
            }, "no-provider-spend"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        authz_memo_scope(),
        Session(f.world.engine) as reader,
    ):
        role_id = reader.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
        capabilities = reader.get(RoleDefinition, role_id).capabilities
        permission = resolve_project_authz(reader, f.world.f.project, f.caller)
        assert permission.can("model.infer")
        admitted = inference.admit_inference(
            reader,
            deployment_id=f.case.deployment,
            actor_id=f.requester,
            idempotency_key=f"revoked-before-execution-{uuid.uuid4()}",
            rows=[{"text": "Complete queued request text"}],
        )
        reader.commit()
        _revoke(f, revoked, role_id, capabilities)
        assert resolve_project_authz(reader, f.world.f.project, f.caller) is permission
        with pytest.raises((HTTPException, inference.ModelInferenceError)) as denied:
            inference.execute_inference(admitted.request_id)
        assert denied.value.status_code in {403, 404}
    provider.assert_not_called()


def test_completed_result_keeps_model_read_while_infer_is_revoked(encoder_access, monkeypatch):
    f = encoder_access
    from backend.models.modeling.serving import ModelInferenceRequest
    from backend.modules.modeling import inference
    from backend.modules.modeling.inference_response import read_saved_response
    from backend.modules.modeling.serving_intents import require_serving_intent
    from backend.tests.integration.access.test_model_serving_access import _provider

    provider = _provider(monkeypatch, f.case)
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        authz_memo_scope(),
        Session(f.world.engine) as reader,
    ):
        role_id = reader.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
        capabilities = reader.get(RoleDefinition, role_id).capabilities
        admitted = inference.admit_inference(
            reader,
            deployment_id=f.case.deployment,
            actor_id=f.requester,
            idempotency_key=f"completed-before-revocation-{uuid.uuid4()}",
            rows=[{"text": "Complete approved input"}],
        )
        reader.commit()
        response = inference.execute_inference(admitted.request_id)
        _revoke(f, "capability", role_id, capabilities)
        request = reader.get(ModelInferenceRequest, admitted.request_id)
        assert read_saved_response(reader, request).predictions == response.predictions
        with pytest.raises(HTTPException):
            require_serving_intent(reader, request, capability="model.infer")
        f.grant()
        with pytest.raises(HTTPException):
            read_saved_response(reader, request)
    assert provider.call_count == 1
