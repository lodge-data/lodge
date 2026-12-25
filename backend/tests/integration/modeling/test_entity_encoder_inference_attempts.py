"""Ordinary M2 job retries preserve failed requests and replay completed attempts."""

import json
from unittest.mock import Mock

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entity_embedding_reconcile import EntityEmbeddingReconcileRun
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference
from backend.modules.modeling.azure_container_apps import AzureInferenceRequestError
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
    create_queued_embedding_reconcile,
)
from backend.tests.integration.access.test_entity_encoder_automatic_authority import (
    _materialize_with_delegation,
)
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
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.workers.entity_embedding_reconcile import run_entity_embedding_reconcile_actor

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("world", ["native"], indirect=True),
    pytest.mark.usefixtures("native_scratch_for_small_tests"),
]


def test_failed_m2_attempt_can_retry_through_the_real_reconcile_worker(encoder_access, monkeypatch):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.candidates import (
        embedding_reconciliation,
        embedding_refresh,
    )

    provider = Mock()
    complete_error = b"Temporary encoder cold-start failure; complete provider evidence"
    outage = True
    adaptive = embedding_refresh.embed_texts_adaptively

    def without_retry_waits(embed, texts, **_kwargs):
        return adaptive(
            embed,
            texts,
            source_refs=_kwargs.get("source_refs"),
            split_retry_delay=0,
            singleton_retry_delays=(),
            sleep=lambda _seconds: None,
        )

    monkeypatch.setattr(embedding_refresh, "embed_texts_adaptively", without_retry_waits)
    factory = embedding_reconciliation.entity_embedder_from_blocking_config

    def capture_worker_callback(*args, **kwargs):
        embed, version = factory(*args, **kwargs)

        def repeated_batch(texts, *, source_refs=None):
            result = embed(texts, source_refs=source_refs)
            assert embed(texts, source_refs=source_refs) == result
            return result

        return repeated_batch, version

    monkeypatch.setattr(
        embedding_reconciliation, "entity_embedder_from_blocking_config", capture_worker_callback
    )

    class Client:
        def __init__(self, _config):
            pass

        def predict(self, **kwargs):
            provider(kwargs)
            if outage:
                raise AzureInferenceRequestError(503, complete_error)
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(f.case.deployment),
                "model_version_id": str(f.case.version),
                "predictions": [{"embedding": [0.0] * 1024} for _ in kwargs["payload"]["rows"]],
                "telemetry": {"cold_start": False, "model_load_ms": 0, "inference_ms": 1},
            }, "stubbed-provider-attempt"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)

    def queue(owner):
        with native_person(f.requester, caller=f.caller):
            run = create_queued_embedding_reconcile(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
            )
            owner.commit()
            return run.id

    with Session(f.world.owner_engine) as owner:
        _, mapping = _materialize_with_delegation(owner, f, monkeypatch)
        entity_type = mapping.mapping_config["entity_type"]
        failed_job_id = queue(owner)
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        with pytest.raises(inference.ModelInferenceError):
            run_entity_embedding_reconcile_actor.fn(str(failed_job_id))
    with Session(f.world.owner_engine) as owner:
        assert owner.get(EntityEmbeddingReconcileRun, failed_job_id).status == "failed"
        failures = owner.exec(
            select(ModelInferenceRequest).order_by(ModelInferenceRequest.created_at)
        ).all()
        failed = failures[0]
        failed_count = len(failures)
        assert failed_count == provider.call_count > 0
        assert all(row.status == "failed" and row.output_object_key for row in failures)
        failed_id, failed_key = failed.id, failed.idempotency_key
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            assert get_object_storage().get(failed.output_object_key) == complete_error
        retry_job_id = queue(owner)
    outage = False
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        run_entity_embedding_reconcile_actor.fn(str(retry_job_id))
    with Session(f.world.owner_engine) as owner:
        job = owner.get(EntityEmbeddingReconcileRun, retry_job_id)
        assert job.status == "succeeded", job.error
        attempts = owner.exec(
            select(ModelInferenceRequest).order_by(ModelInferenceRequest.created_at)
        ).all()
        assert len(attempts) == failed_count + 1
        failed, succeeded = attempts[0], attempts[-1]
        assert all(row.status == "failed" for row in attempts[:-1])
        assert failed.id == failed_id and failed.status == "failed"
        assert succeeded.status == "succeeded" and succeeded.id != failed.id
        assert succeeded.idempotency_key != failed_key
        assert succeeded.idempotency_key.rsplit(":", 1)[1] == failed_key.rsplit(":", 1)[1]
        assert len(succeeded.idempotency_key) <= 128
        assert succeeded.input_sha256 == failed.input_sha256
        assert succeeded.requested_by == failed.requested_by == f.requester
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            original_input = json.loads(get_object_storage().get(succeeded.input_object_key))
            rows, source_refs = original_input["rows"], original_input["source_refs"]
            assert len(source_refs) == len(rows) and source_refs
        contract = owner.exec(
            select(EntityResolutionContract).where(
                EntityResolutionContract.entity_type_name == entity_type,
                EntityResolutionContract.enabled.is_(True),
            )
        ).one()
        assert job.progress[MODEL_REQUESTER_KEY][str(contract.id)]["actor_id"] == str(f.requester)
        with native_person(f.requester, caller=f.caller):
            with Session(f.world.engine) as reader:
                with pytest.raises(inference.ModelInferenceError) as unchanged_api:
                    inference.admit_inference(
                        reader,
                        deployment_id=f.case.deployment,
                        actor_id=f.requester,
                        idempotency_key=failed_key,
                        rows=rows,
                        source_refs=source_refs,
                    )
                assert unchanged_api.value.code == "inference_already_started"
        assert len(owner.exec(select(ModelInferenceRequest)).all()) == failed_count + 1
        unchanged_job_id = queue(owner)
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        run_entity_embedding_reconcile_actor.fn(str(unchanged_job_id))
    with Session(f.world.owner_engine) as owner:
        assert owner.get(EntityEmbeddingReconcileRun, unchanged_job_id).status == "succeeded"
        assert len(owner.exec(select(ModelInferenceRequest)).all()) == failed_count + 1
    assert provider.call_count == failed_count + 1
