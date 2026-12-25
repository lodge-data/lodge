"""A physical runner handoff captures source floors added after admission."""

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.assets import AssetKind
from backend.modules.modeling import inference, inference_routing, runner_inference
from backend.modules.modeling.runner_inference_contracts import RunnerInferenceCapability
from backend.modules.modeling.runner_protocol import RunnerIdentity
from backend.modules.modeling.runner_registry import register_runner
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements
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
from backend.tests.integration.modeling.test_runner_inference import _completion
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def test_actual_runner_claim_and_completion_preserve_execution_time_input_floor(
    world, monkeypatch, request
):
    w = world
    with serving_case(w, monkeypatch, managed=True) as case:
        with Session(w.owner_engine) as owner:
            row = Entity(
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                entity_type="runner-use-input",
                canonical_name="Complete runner source text",
            )
            owner.add(row)
            owner.commit()
            entity_id, label = row.id, row.canonical_name
        with w.as_viewer() as reader:
            admitted = inference.admit_inference(
                reader.session,
                deployment_id=case.deployment,
                actor_id=uuid.UUID(case.user.user_id),
                idempotency_key="runner-actual-use-floor",
                rows=[{"text": label}],
                source_refs=[
                    {"asset_kind": "entity", "asset_id": str(entity_id), "properties": []}
                ],
            )
            reader.session.commit()
            request_id = admitted.request_id
        source = uuid.uuid4()
        w.grant(w.f.first, w.f.second, w.f.marking)
        with Session(w.owner_engine) as owner:
            replace_source_contributions(
                owner,
                w.f.project,
                source_kind="direct",
                source_id=source,
                contributions=[
                    Contribution(
                        AssetKind.ENTITY,
                        entity_id,
                        AccessRequirements(markings=frozenset({w.f.marking})),
                    )
                ],
            )
            saved = owner.get(ModelInferenceRequest, request_id)
            identity = inference_routing._identity(owner, saved)
            registered, _ = register_runner(
                owner,
                tenant_id=w.f.tenant,
                name="Actual source-floor runner",
                labels=["tenant-compute"],
                actor_id=uuid.UUID(case.user.user_id),
            )
            owner.commit()
            runner = RunnerIdentity(
                registered.id, registered.tenant_id, registered.name, tuple(registered.labels)
            )

            def cleanup_runner():
                with Session(w.owner_engine) as cleanup:
                    cleanup.delete(cleanup.get(ModelComputeRunner, runner.id))
                    cleanup.commit()

            request.addfinalizer(cleanup_runner)
            capability = RunnerInferenceCapability(identity=identity, available=True)
            runner_inference.record_capabilities(owner, runner, [capability])
        claims = []

        def sessions():
            return Session(w.engine)

        def local(_seconds):
            claim = runner_inference.claim_inference(sessions, runner, [capability])
            assert claim is not None and claim.rows == [{"text": label}]
            assert "source_refs" not in claim.model_dump()
            claims.append(claim)
            with sessions() as writer:
                runner_inference.complete_inference(writer, runner, request_id, _completion(claim))

        monkeypatch.setattr(inference_routing.time, "sleep", local)
        monkeypatch.setattr(
            inference,
            "AzureModelInferenceClient",
            lambda *_: pytest.fail("Actual runner route must not spend Azure inference"),
        )
        with w.as_viewer():
            assert inference.execute_inference(request_id).predictions == [{"prediction": "local"}]
        assert len(claims) == 1
        with Session(w.owner_engine) as owner:
            replace_source_contributions(
                owner, w.f.project, source_kind="direct", source_id=source, contributions=[]
            )
            owner.commit()
        w.grant(w.f.first, w.f.second)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                inference._request_response(
                    reader.session, reader.session.get(ModelInferenceRequest, request_id)
                )
            assert denied.value.status_code == 403
