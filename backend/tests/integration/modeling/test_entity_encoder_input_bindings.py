"""Entity M2 calls bind exact source records to admission and callback replay keys."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import EmbeddingBatch
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    entity_embedder_from_blocking_config,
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

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("binding", ["missing", "short", "extra"])
def test_contract_embedding_refuses_source_free_or_misaligned_inputs(
    encoder_access, monkeypatch, binding
):
    f = encoder_access
    from backend.modules.modeling import inference

    admit = Mock(side_effect=AssertionError("invalid bindings cannot reach admission"))
    monkeypatch.setattr(inference, "admit_inference", admit)
    refs = None if binding == "missing" else [] if binding == "short" else [f.input_ref] * 2
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        embed, _ = entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            actor_id=f.requester,
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        with pytest.raises(HTTPException) as denied:
            embed(["Complete entity input"], source_refs=refs)
        assert denied.value.status_code == (409 if binding == "missing" else 422)
    admit.assert_not_called()


def test_same_text_with_different_entity_refs_has_a_distinct_governed_request_key(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.modeling import inference

    calls = []

    def admission(reader, **kwargs):
        assert get_access_principal().principal_id == str(f.requester)
        calls.append((kwargs["idempotency_key"], kwargs["source_refs"]))
        return SimpleNamespace(
            replay=SimpleNamespace(predictions=[{"embedding": [0.0] * 1024}]),
            request_id=uuid.uuid4(),
        )

    monkeypatch.setattr(inference, "admit_inference", admission)
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        other = Entity(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type="encoder-direct-input",
            canonical_name="Complete entity input",
        )
        owner.add(other)
        owner.commit()
        other_ref = {"asset_kind": "entity", "asset_id": str(other.id), "properties": []}
        embed, _ = entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            actor_id=f.requester,
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        for reference in [f.input_ref, other_ref, f.input_ref]:
            result = embed(["Complete entity input"], source_refs=[reference])
            assert isinstance(result, EmbeddingBatch)
            assert result.vectors == [[0.0] * 1024]
            assert len(result.inference_request_ids) == 1
    assert calls[0][0] == calls[2][0] and calls[0][0] != calls[1][0]
    assert [refs for _, refs in calls] == [[f.input_ref], [other_ref], [f.input_ref]]


def test_contract_free_native_vocabulary_keeps_its_explicit_text_only_path(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.modeling import inference

    admit = Mock(
        return_value=SimpleNamespace(
            replay=SimpleNamespace(predictions=[{"embedding": [0.0] * 1024}]), request_id=None
        )
    )
    monkeypatch.setattr(inference, "admit_inference", admit)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        embed, _ = entity_embedder_from_blocking_config(
            f.config, session=reader, actor_id=f.requester, project_id=f.world.f.project
        )
        assert embed(["A native vocabulary term"]) == [[0.0] * 1024]
    assert admit.call_args.kwargs["source_refs"] is None
