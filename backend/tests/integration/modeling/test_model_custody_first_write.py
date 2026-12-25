"""Preparation rejects even direct or stale protected producers before publication."""

import gzip
import json
import uuid
from unittest.mock import Mock

import pytest
from alembic import command
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionCheckpoint
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates import embedding_refresh
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import EmbeddingBatch
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_MODEL_INPUT,
    CHECKPOINT_MODEL_INPUT_USE,
    ResolutionCheckpointStore,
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
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import _protected_input, _provider, _refresh
from backend.tests.support.historical_access import migration_config
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

# The revision a release records after preparing and before every runtime converges.
_PREPARED = "0754a"

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("writer", ["refresh_binary", "refresh_orm", "binary_direct"])
def test_prepared_schema_rejects_valid_receipt_stale_callback_before_any_vector_write(
    encoder_access, monkeypatch, writer
):
    f = encoder_access
    entity_id, _ = _protected_input(f, property_only=False)
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    provider = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 1
    with Session(f.world.owner_engine) as owner:
        row = owner.exec(
            select(EntityEmbedding).where(EntityEmbedding.entity_id == entity_id)
        ).one()
        vector = [float(value) for value in row.embedding]
        receipt, rendered_hash, entity_type = (
            row.inference_request_id,
            row.rendered_hash,
            row.entity_type_name,
        )
        assert receipt is not None
        owner.delete(row)
        owner.commit()
    stale = Mock(return_value=EmbeddingBatch([vector], [receipt]))
    if writer == "refresh_orm":
        monkeypatch.setattr(
            embedding_refresh, "_postgres_binary_upsert_embeddings", lambda *_a, **_k: False
        )
    command.stamp(migration_config(f.world.owner_engine), _PREPARED)
    with Session(f.world.owner_engine) as owner:
        with pytest.raises(HTTPException) as denied:
            if writer == "binary_direct":
                embedding_refresh._postgres_binary_upsert_embeddings(
                    owner,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    model_version=f.config["embedding_model_version"],
                    rows=[(uuid.uuid4(), entity_id, entity_type, rendered_hash, vector, receipt)],
                )
            else:
                embedding_refresh.refresh_entity_embeddings(
                    owner,
                    stale,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    entity_type_name=f.contract.entity_type_name,
                    model_version=f.config["embedding_model_version"],
                )
        assert denied.value.status_code == 409 and "runtime activation" in str(denied.value.detail)
        assert (
            owner.exec(select(EntityEmbedding).where(EntityEmbedding.entity_id == entity_id)).all()
            == []
        )
    stale.assert_not_called()
    provider.assert_called_once()


@pytest.mark.parametrize("kind", [CHECKPOINT_MODEL_INPUT, CHECKPOINT_MODEL_INPUT_USE])
def test_prepared_schema_rejects_real_zero_input_checkpoint_republication_before_storage(
    encoder_access, monkeypatch, kind
):
    f = encoder_access
    provider = _provider(f, monkeypatch)
    run_id, candidates = ordinary_m2_run(f, monkeypatch, require_candidates=False)
    assert candidates == []
    provider.assert_not_called()
    with project_storage_scope(f.world.f.tenant, f.world.f.project):
        backend = get_object_storage()
        with Session(f.world.owner_engine) as owner:
            manifests = owner.exec(
                select(EntityResolutionCheckpoint).where(
                    EntityResolutionCheckpoint.producer_run_id == run_id,
                    EntityResolutionCheckpoint.checkpoint_kind == kind,
                )
            ).all()
            assert len(manifests) == 1
            manifest = manifests[0]
            payload = json.loads(gzip.decompress(backend.get(manifest.artifact_key)))["payload"]
            digest, row_count, metadata = (
                manifest.input_digest,
                manifest.row_count,
                dict(manifest.metadata_json),
            )
            assert row_count == (0 if kind == CHECKPOINT_MODEL_INPUT else 1)
            backend.delete(manifest.artifact_key)
            owner.delete(manifest)
            owner.commit()
        put = Mock(wraps=backend.put)
        monkeypatch.setattr(backend, "put", put)
        store = ResolutionCheckpointStore(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            run_id=run_id,
            session_factory=lambda: Session(f.world.owner_engine),
            storage=backend,
        )
        command.stamp(migration_config(f.world.owner_engine), _PREPARED)
        with pytest.raises(HTTPException) as denied:
            store.save(
                kind=kind,
                input_digest=digest,
                payload=payload,
                row_count=row_count,
                metadata=metadata,
            )
        assert denied.value.status_code == 409 and "runtime activation" in str(denied.value.detail)
        put.assert_not_called()
        with Session(f.world.owner_engine) as owner:
            assert (
                owner.exec(
                    select(EntityResolutionCheckpoint).where(
                        EntityResolutionCheckpoint.producer_run_id == run_id,
                        EntityResolutionCheckpoint.checkpoint_kind == kind,
                    )
                ).all()
                == []
            )
