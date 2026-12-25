"""Every cached vector keeps its own committed inference receipt."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    refresh_entity_embeddings,
)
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
from backend.tests.support.entity_encoder_inputs import (
    _capture_requests,
    _input_is_readable,
    _protected_input,
    _provider,
    _refresh,
)

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _vector(f, entity_id):
    with Session(f.world.owner_engine) as owner:
        return (
            owner.execute(
                text(
                    "SELECT rendered_hash,embedding::text AS vector,inference_request_id "
                    "FROM entity_embeddings WHERE entity_id=:id AND model_version=:version"
                ),
                {"id": entity_id, "version": f.config["embedding_model_version"]},
            )
            .mappings()
            .one()
        )


def test_vector_and_receipt_update_rollback_together_and_legacy_null_refreshes(
    encoder_access, monkeypatch
):
    f = encoder_access
    entity_id, _ = _protected_input(f, property_only=False)
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    before = _vector(f, entity_id)
    assert before.inference_request_id is not None
    with Session(f.world.owner_engine) as owner:
        entity = owner.get(Entity, entity_id)
        entity.canonical_name = "Changed complete input for an atomic rollback"
        owner.add(entity)
        owner.commit()
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        embed, model_version = entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            actor_id=uuid.UUID(f.case.user.user_id),
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        stats = refresh_entity_embeddings(
            owner,
            embed,
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type_name=f.contract.entity_type_name,
            model_version=model_version,
            commit_per_batch=False,
        )
        assert stats["embedded"] == 1
        pending = owner.exec(
            select(EntityEmbedding).where(EntityEmbedding.entity_id == entity_id)
        ).one()
        assert pending.inference_request_id != before.inference_request_id
        assert pending.rendered_hash != before.rendered_hash
        owner.rollback()
    assert _vector(f, entity_id) == before
    assert _refresh(f, monkeypatch)["embedded"] == 1
    current = _vector(f, entity_id)
    assert current.inference_request_id != before.inference_request_id
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("DELETE FROM model_inference_requests WHERE id=:id"),
            {"id": current.inference_request_id},
        )
        owner.commit()
    assert _vector(f, entity_id).inference_request_id is None
    assert _refresh(f, monkeypatch)["embedded"] == 1
    repaired = _vector(f, entity_id)
    assert repaired.inference_request_id not in {None, current.inference_request_id}
    assert repaired.vector == current.vector and repaired.rendered_hash == current.rendered_hash
    assert received.call_count == 4


def test_same_byte_cache_overwrite_does_not_replace_the_original_inference_floor(
    encoder_access, monkeypatch, tmp_path
):
    f = encoder_access
    entity_id, _ = _protected_input(f, property_only=False)
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    before = _vector(f, entity_id)
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"),
            {"id": entity_id},
        )
        owner.execute(
            text("UPDATE entity_embeddings SET inference_request_id=NULL WHERE entity_id=:id"),
            {"id": entity_id},
        )
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second)
    assert _input_is_readable(f, entity_id, False)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    after = _vector(f, entity_id)
    _capture_requests(f, tmp_path)
    assert after.vector == before.vector and after.rendered_hash == before.rendered_hash
    assert after.inference_request_id != before.inference_request_id
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        assert inference._request_response(
            reader, reader.get(ModelInferenceRequest, after.inference_request_id)
        ).predictions
        with pytest.raises(HTTPException) as denied:
            inference._request_response(
                reader, reader.get(ModelInferenceRequest, before.inference_request_id)
            )
        assert denied.value.status_code == 403
    assert received.call_count == 2
