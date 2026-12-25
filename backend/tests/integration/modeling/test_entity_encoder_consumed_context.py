"""Ordinary M2 runs freeze exact input custody through replacement and revocation."""

import gzip
import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionCheckpoint
from backend.modules.modeling import inference
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    render_entity_input,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    entity_embedder_from_blocking_config,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_INPUT,
    CHECKPOINT_MODEL_INPUT,
)
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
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
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import _protected_input, _provider, _refresh

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _setup(f, monkeypatch):
    private_id, _ = _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        other = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name="Other full input",
        )
        owner.add(other)
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    return private_id


def _inference_body_reads(f, monkeypatch):
    from unittest.mock import Mock

    with project_storage_scope(f.world.f.tenant, f.world.f.project):
        backend = get_object_storage()
    getter = Mock(wraps=backend.get)
    proxy = SimpleNamespace(get=getter)
    monkeypatch.setattr(
        "backend.modules.modeling.inference_response.get_object_storage", lambda: proxy
    )
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates.embedding_custody.get_object_storage",
        lambda: proxy,
    )
    return getter


def _ann(f, monkeypatch):
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=f.world.f.tenant,
        project_id=f.world.f.project,
        project_branch_id=None,
        created_by=f.requester,
        metadata_json={MODEL_REQUESTER_KEY: f.authority},
    )
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        return _embedding_candidate_result(owner, run=run, contract=f.contract, settings=f.config)


@pytest.mark.parametrize("sealed", [True, False])
def test_public_or_legacy_unsealed_request_cannot_sponsor_an_unrelated_cached_vector(
    encoder_access, monkeypatch, sealed
):
    f = encoder_access
    private_id = _setup(f, monkeypatch)
    assert _ann(f, monkeypatch).pair_keys
    with Session(f.world.owner_engine) as owner:
        row = owner.get(Entity, private_id)
        rendered, _ = render_entity_input(
            canonical_name=row.canonical_name,
            entity_type=row.entity_type,
            aliases=row.aliases,
            properties=row.properties,
        )
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        admitted = inference.admit_inference(
            reader,
            deployment_id=f.case.deployment,
            actor_id=f.requester,
            idempotency_key="unrelated-readable-public-input",
            rows=[{"text": rendered}],
            source_refs=[f.input_ref] if sealed else None,
        )
        reader.commit()
        inference.execute_inference(admitted.request_id)
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text(
                "UPDATE entity_embeddings SET inference_request_id=:request WHERE entity_id=:entity"
            ),
            {"request": admitted.request_id, "entity": private_id},
        )
        owner.commit()
    with pytest.raises(HTTPException) as denied:
        _ann(f, monkeypatch)
    assert denied.value.status_code == 409


def test_archived_null_receipt_is_outside_knn_but_live_null_requires_authorized_refresh(
    encoder_access, monkeypatch
):
    f = encoder_access
    private_id = _setup(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        archived = Entity(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type=f.contract.entity_type_name,
            canonical_name="Archived full input",
        )
        owner.add(archived)
        owner.commit()
        archived_id = archived.id
    assert _refresh(f, monkeypatch)["embedded"] == 1
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE entities SET archived_at=now() WHERE id=:id"), {"id": archived_id}
        )
        owner.execute(
            text("UPDATE entity_embeddings SET inference_request_id=NULL WHERE entity_id=:id"),
            {"id": archived_id},
        )
        owner.commit()
    result = _ann(f, monkeypatch)
    assert result.pair_keys and all(str(archived_id) not in pair for pair in result.pair_keys)
    assert {item["entity_id"] for item in result.model_inputs} >= {str(private_id)}
    assert str(archived_id) not in {item["entity_id"] for item in result.model_inputs}
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE entities SET archived_at=NULL WHERE id=:id"), {"id": archived_id}
        )
        owner.commit()
    with pytest.raises(HTTPException) as missing:
        _ann(f, monkeypatch)
    assert missing.value.status_code == 409
    assert _refresh(f, monkeypatch)["embedded"] == 1
    assert _ann(f, monkeypatch).pair_keys


def test_same_byte_concurrent_replacement_cannot_rewrite_an_ordinary_runs_source_floor(
    encoder_access, monkeypatch
):
    f = encoder_access
    private_id = _setup(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        old_ids = set(owner.exec(select(EntityEmbedding.inference_request_id)).all())
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"), {"id": private_id}
        )
        owner.commit()
        rows = owner.exec(
            select(Entity).where(Entity.entity_type == f.contract.entity_type_name)
        ).all()
        rendered = [
            render_entity_input(
                canonical_name=row.canonical_name,
                entity_type=row.entity_type,
                aliases=row.aliases,
                properties=row.properties,
            )
            for row in rows
        ]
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
        weaker = embed(
            [item[0] for item in rendered],
            source_refs=[
                {"asset_kind": "entity", "asset_id": str(row.id), "properties": item[1]}
                for row, item in zip(rows, rendered, strict=True)
            ],
        )
    new_id = weaker.inference_request_ids[0]
    assert new_id not in old_ids
    from backend.modules.ontology.identity_resolution.candidates import postgres_ann

    capture = postgres_ann.context_from_row
    replacements = []

    def replace_after_statement(row):
        if not replacements:
            with Session(f.world.owner_engine) as owner:
                owner.execute(
                    text("UPDATE entity_embeddings SET inference_request_id=:id"), {"id": new_id}
                )
                owner.commit()
            replacements.append(new_id)
        return capture(row)

    monkeypatch.setattr(postgres_ann, "context_from_row", replace_after_statement)
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    assert replacements == [new_id]
    with Session(f.world.owner_engine) as owner:
        contexts = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT
            )
        ).all()
        assert len(contexts) == 1
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            envelope = json.loads(
                gzip.decompress(get_object_storage().get(contexts[0].artifact_key))
            )
        assert {uuid.UUID(item["request_id"]) for item in envelope["payload"]["results"]} == old_ids
    f.grant(f.world.f.first, f.world.f.second)
    assert {item["request_id"] for item in _ann(f, monkeypatch).model_inputs} == {str(new_id)}
    from backend.models.knowledge.identity_resolution import EntityResolutionRun

    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        with pytest.raises(HTTPException) as denied:
            require_resolution_run_model_reads(
                reader, [reader.get(EntityResolutionRun, run_id)], user=f.caller
            )
        assert denied.value.status_code == 403


@pytest.mark.parametrize("missing", ["empty", "partial"])
def test_valid_checksum_candidate_artifact_cannot_omit_consumed_context(
    encoder_access, monkeypatch, missing
):
    f = encoder_access
    _setup(f, monkeypatch)
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        manifest = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_CANDIDATE_INPUT,
                EntityResolutionCheckpoint.producer_run_id == run_id,
            )
        ).one()
        context_manifest = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT,
            )
        ).one()
        from backend.modules.ontology.identity_resolution.candidates import model_input_checkpoints

        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            storage = get_object_storage()
            envelope = json.loads(gzip.decompress(storage.get(manifest.artifact_key)))
            context = json.loads(gzip.decompress(storage.get(context_manifest.artifact_key)))
            context["payload"]["results"] = context["payload"]["results"][
                : 0 if missing == "empty" else 1
            ]
            count = len(context["payload"]["results"])
            digest = model_input_checkpoints.context_digest(context["payload"])
            context["input_digest"] = digest
            context_bytes = gzip.compress(json.dumps(context).encode(), mtime=0)
            storage.put(
                context_manifest.artifact_key, context_bytes, content_type="application/gzip"
            )
            context_manifest.input_digest = digest
            context_manifest.row_count = count
            context_manifest.artifact_sha256 = hashlib.sha256(context_bytes).hexdigest()
            # The envelope, checksum, pointer and both counts are all valid.
            # Only the original pair's required input coverage is now incomplete.
            envelope["payload"]["model_inputs_digest"] = digest
            envelope["payload"]["model_input_count"] = count
            encoded = gzip.compress(json.dumps(envelope).encode(), mtime=0)
            storage.put(manifest.artifact_key, encoded, content_type="application/gzip")
        manifest.artifact_sha256 = hashlib.sha256(encoded).hexdigest()
        owner.add(context_manifest)
        owner.add(manifest)
        owner.commit()
    from backend.models.knowledge.identity_resolution import EntityResolutionRun

    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        with pytest.raises(HTTPException) as denied:
            require_resolution_run_model_reads(
                reader, [reader.get(EntityResolutionRun, run_id)], user=f.caller
            )
        assert denied.value.status_code == 409


def test_empty_actual_model_pool_and_multishard_context_reuse_are_complete(
    encoder_access, monkeypatch, tmp_path
):
    f = encoder_access
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        CHECKPOINT_MODEL_INPUT_USE,
    )

    empty_run, empty_candidates = ordinary_m2_run(f, monkeypatch, require_candidates=False)
    assert empty_candidates == []
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, empty_run)], user=f.caller
        )
    _setup(f, monkeypatch)
    f.config = {**f.config, "embedding_shards": 3}
    bodies = _inference_body_reads(f, monkeypatch)
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        manifests = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.producer_run_id == run_id,
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_CANDIDATE_INPUT,
            )
        ).all()
        assert len(manifests) == 3
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            payloads = [
                json.loads(gzip.decompress(get_object_storage().get(row.artifact_key)))["payload"]
                for row in manifests
            ]
        assert len({payload["model_inputs_digest"] for payload in payloads}) == 1
        assert all("model_inputs" not in payload for payload in payloads)
        contexts = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT,
                EntityResolutionCheckpoint.input_digest == payloads[0]["model_inputs_digest"],
            )
        ).all()
        uses = owner.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.producer_run_id == run_id,
                EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT_USE,
            )
        ).all()
        assert len(contexts) == 1 and len(uses) == 3
        with project_storage_scope(f.world.f.tenant, f.world.f.project):
            storage = get_object_storage()
            pool_bytes = len(storage.get(contexts[0].artifact_key))
            candidate_bytes = sum(len(storage.get(row.artifact_key)) for row in manifests)
            use_bytes = sum(len(storage.get(row.artifact_key)) for row in uses)
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
            require_resolution_run_model_reads(
                reader, [reader.get(EntityResolutionRun, run_id)], user=f.caller
            )
    finally:
        event.remove(Engine, "before_cursor_execute", capture)
    request_loads = [
        statement
        for statement in statements
        if "FROM model_inference_requests" in statement and " IN (" in statement
    ]
    (tmp_path / "context-reuse-query-evidence.json").write_text(
        json.dumps(
            {
                "shards": 3,
                "input_artifacts": len(manifests),
                "pool_artifacts": len(contexts),
                "use_artifacts": len(uses),
                "pool_bytes": pool_bytes,
                "candidate_input_bytes": candidate_bytes,
                "input_use_bytes": use_bytes,
                "total_selects": sum(
                    statement.lstrip().upper().startswith("SELECT") for statement in statements
                ),
                "bulk_request_loads": len(request_loads),
                "inference_body_gets": bodies.call_count,
                "statements": statements,
            },
            indent=2,
        )
        + "\n"
    )

    assert len(request_loads) == 1
    assert bodies.call_count == 2
