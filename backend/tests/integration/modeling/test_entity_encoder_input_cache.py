"""Cached M2 vectors and checkpoints retain their consumed entity input floor."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.candidates.classification import (
    CandidateBatchState,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
    process_candidate_partition,
)
from backend.tests.integration.access.test_entity_encoder_worker_authority import Checkpoints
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
from backend.tests.support.entity_encoder_access import system_actor
from backend.tests.support.entity_encoder_inputs import (
    _input_is_readable,
    _model_source_stays_readable,
    _protected_input,
    _provider,
    _refresh,
)

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _run(f):
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=f.world.f.tenant,
        project_id=f.world.f.project,
        created_by=f.requester,
        contract_id=f.contract.id,
        contract_version=f.contract.version,
        metadata_json={MODEL_REQUESTER_KEY: f.authority},
    )


def _inputs(f, monkeypatch):
    private_id, _ = _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        owner.add(
            Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name="Other complete cache input",
            )
        )
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    assert received.call_count == 1
    return private_id, received


def _revoke(f, private_id):
    f.grant(f.world.f.first, f.world.f.second)
    assert not _input_is_readable(f, private_id, False)
    _model_source_stays_readable(f)


def test_cached_vectors_recheck_consumed_entity_access_before_ann(encoder_access, monkeypatch):
    f = encoder_access
    private_id, received = _inputs(f, monkeypatch)
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        run = _run(f)
        before = _embedding_candidate_result(owner, run=run, contract=f.contract, settings=f.config)
        assert any(str(private_id) in pair.split(":") for pair in before.pair_keys)
        _revoke(f, private_id)
        with pytest.raises(HTTPException) as denied:
            _embedding_candidate_result(owner, run=run, contract=f.contract, settings=f.config)
        assert denied.value.status_code in {403, 404}
    assert received.call_count == 1


@pytest.mark.parametrize("cache", ["input", "completed"])
def test_restored_partition_rechecks_its_original_entity_inputs(encoder_access, monkeypatch, cache):
    f = encoder_access
    private_id, received = _inputs(f, monkeypatch)
    store, run = Checkpoints(), _run(f)
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        builder = Mock(
            side_effect=lambda: _embedding_candidate_result(
                owner, run=run, contract=f.contract, settings=f.config
            )
        )

        def partition():
            return process_candidate_partition(
                owner,
                checkpoint_store=store,
                run=run,
                contract=f.contract,
                state=CandidateBatchState(),
                pair_actions={},
                seen_digests=set(),
                progress=None,
                lane="embedding_ann",
                shard_index=0,
                shard_count=1,
                settings=f.config,
                source_policy=SimpleNamespace(
                    blocking_namespaces=[],
                    hard_namespaces=[],
                    weak_namespaces=[],
                    concrete_roles={},
                    concrete_source_asset_conflicts={},
                    concrete_strategies={},
                    blocking_property_rules=[],
                    concrete_property_rules={},
                ),
                scope=SimpleNamespace(all_world=True, comparable=[], excluded_non_world=[]),
                embedding_safety_cap_multiplier=1,
                embedding_frontier_entity_ids=None,
                scoring_batch_size=100,
                build_pair_result=builder,
                score_batch=lambda _pairs, _last: None,
            )

        assert partition().fresh_pair_count > 0
        if cache == "input":
            store.payloads = {
                key: value
                for key, value in store.payloads.items()
                if key[0] in {"candidate_input_v1", "m2_vector_inputs_v1"}
            }
        assert partition().fresh_pair_count > 0
        builder.reset_mock()
        _revoke(f, private_id)
        with pytest.raises(HTTPException) as denied:
            partition()
        assert denied.value.status_code in {403, 404}
        builder.assert_not_called()
    assert received.call_count == 1
