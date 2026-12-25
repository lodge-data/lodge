"""Configured resolution scoring obeys Model Workspace quotas and evidence."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference
from backend.modules.ontology.identity_resolution.candidates import governed_scoring
from backend.modules.ontology.identity_resolution.scoring_models import (
    ReadyResolutionModel,
    resolution_model_metadata,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError
from backend.tests.integration.modeling.test_modeling_inference import (
    _patch_storage_and_session,
    _seed_ready_deployment,
)
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


def test_resolution_uses_governed_inference_and_preserves_evidence(
    db_session, project, admin_user, monkeypatch
):
    deployment = _seed_ready_deployment(
        db_session,
        project=project,
        actor=admin_user,
        max_requests_per_minute=3,
        runtime_kind="approved_custom",
        training_spec={"kind": "lodge_managed_import"},
        release_policy={
            "resolution_scorer": {
                "enabled": True,
                "served_model_id": "m3-test",
                "render_version": 7,
                "channel": "production",
            }
        },
        max_request_rows=1,
    )
    model = db_session.get(ModelAsset, deployment.model_id)
    card = ModelCardRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        model_version_id=deployment.model_version_id,
        revision=1,
        review_status="approved",
        summary="Test M3",
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        evidence_snapshot={},
        created_by=admin_user.id,
    )
    db_session.add(card)
    db_session.add(model)
    db_session.commit()
    metadata = resolution_model_metadata(
        ReadyResolutionModel(
            model.id,
            model.name,
            7,
            "m3-test",
            deployment.model_version_id,
            deployment.id,
            card.id,
            True,
        )
    )
    contract = SimpleNamespace(
        id=uuid.uuid4(), project_id=project.id, tenant_id=project.tenant_id, metadata_json=metadata
    )
    storage = _patch_storage_and_session(monkeypatch, db_session)

    @contextmanager
    def work_session(requester, *, project_id):
        assert (requester, project_id) == (admin_user.id, project.id)
        yield db_session

    # Delegation itself is covered by test_resolution_m3_delegation; this pins
    # quotas and evidence for the delegator's admissions.
    monkeypatch.setattr(governed_scoring, "scorer_requester", lambda contract: admin_user.id)
    monkeypatch.setattr(governed_scoring, "delegated_scorer_session", work_session)
    calls = []

    class Client:
        def __init__(self, config):
            pass

        def predict(self, **kwargs):
            body = kwargs["payload"]
            calls.append(body)
            assert len(body["rows"]) == 1
            return {
                "request_id": body["request_id"],
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [{"outcome": "distinct", "confidence": 0.99}],
                "telemetry": {
                    "inference_ms": 1.0,
                    "cold_start": False,
                    "model_load_ms": 0.0,
                    "governed_pair_schema": "identity_evidence_v1",
                },
            }, "test-provider-request"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
    score = governed_scoring.configured_model_batch_scorer(
        db_session, contract=contract, model_identity="governed-runtime"
    )
    evidence = "full evidence " * 500
    pairs = [["left", "right", evidence], ["other left", "other right", "other evidence"]]
    assert score(pairs) == [{"outcome": "distinct", "confidence": 0.99}] * 2
    requests = db_session.exec(
        select(ModelInferenceRequest).where(ModelInferenceRequest.deployment_id == deployment.id)
    ).all()
    assert len(requests) == 2
    assert all(row.status == "succeeded" and row.accrued_cost_microusd > 0 for row in requests)
    saved = [json.loads(storage.get(row.input_object_key))["rows"][0] for row in requests]
    assert {row["identity_evidence"] for row in saved} == {evidence, "other evidence"}
    assert all(row.output_sha256 and row.output_object_key for row in requests)
    assert len(calls) == 2
    assert score(pairs) == [{"outcome": "distinct", "confidence": 0.99}] * 2
    assert len(calls) == 2  # Identical requests replay persisted evidence.
    score_new_attempt = governed_scoring.configured_model_batch_scorer(
        db_session, contract=contract, model_identity="governed-runtime"
    )
    # The per-minute limit is backpressure: the fourth pair waits, then holds
    # with the specific reason once the wait deadline passes.
    monkeypatch.setattr(governed_scoring, "ADMISSION_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(governed_scoring, "ADMISSION_BACKOFF_INITIAL_SECONDS", 0.05)
    with pytest.raises(AdjudicatorFailedError, match="rate limit.*inference_rate_exceeded"):
        score_new_attempt([["third", "pair"], ["fourth", "pair"]])
    assert len(calls) == 3  # The fourth pair was rejected before transport.
    version = db_session.get(ModelVersion, deployment.model_version_id)
    version.state = "retired"
    db_session.add(version)
    db_session.commit()
    with pytest.raises(ValueError, match="version is not approved"):
        score([["new", "pair"]])
    assert len(calls) == 3
