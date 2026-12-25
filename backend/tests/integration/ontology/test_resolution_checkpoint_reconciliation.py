"""Recovery and concurrency behavior for durable resolution checkpoints."""

from __future__ import annotations

import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_QUEUED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_INPUT,
    CHECKPOINT_CODEX_PACKET,
    ResolutionCheckpointError,
    ResolutionCheckpointStore,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("exclude_remaining", [False, True])
def test_candidate_retrieval_and_scored_packets_survive_scoring_interruption(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
    exclude_remaining: bool,
) -> None:
    from backend.modules.ontology.identity_resolution.candidates.classification import (
        CandidateBatchState,
    )
    from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
        process_candidate_partition,
    )

    run, store = _checkpoint_store(db_session, session_factory, project, tmp_path)
    contract = db_session.get(EntityResolutionContract, run.contract_id)
    pairs = [f"{uuid.uuid4()}:{uuid.uuid4()}" for _ in range(2)]
    builds, model_calls, visited = [], [], []
    fail = True
    excluded = set()

    def build():
        builds.append(True)
        return SimpleNamespace(pair_keys=pairs, stats={"candidate_pairs_truncated": True})

    def score(batch, truncated):
        nonlocal fail
        assert truncated is True
        visited.extend(batch)
        for key in batch:
            digest = hashlib.sha256(key.encode()).hexdigest()
            if store.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) is None:
                model_calls.append(key)
                store.save(
                    kind=CHECKPOINT_CODEX_PACKET,
                    input_digest=digest,
                    payload={"results": {key: {"outcome": "distinct"}}},
                    row_count=1,
                )
        if fail:
            fail = False
            raise RuntimeError("scorer interrupted after its first saved packet")

    source_policy = SimpleNamespace(
        **dict.fromkeys(
            (
                "blocking_namespaces",
                "hard_namespaces",
                "weak_namespaces",
                "concrete_roles",
                "concrete_source_asset_conflicts",
                "concrete_strategies",
                "blocking_property_rules",
                "concrete_property_rules",
            )
        )
    )

    def process():
        return process_candidate_partition(
            db_session,
            checkpoint_store=store,
            run=run,
            contract=contract,
            state=CandidateBatchState(),
            pair_actions={},
            seen_digests=set(),
            progress=None,
            lane="embedding",
            shard_index=0,
            shard_count=1,
            settings={},
            source_policy=source_policy,
            scope=SimpleNamespace(all_world=True, comparable=(), excluded_non_world=()),
            embedding_safety_cap_multiplier=1,
            embedding_frontier_entity_ids=None,
            scoring_batch_size=1,
            build_pair_result=build,
            score_batch=score,
            load_excluded_pair_keys=lambda keys: excluded & keys,
        )

    with pytest.raises(RuntimeError, match="scorer interrupted"):
        process()
    db_session.rollback()
    assert len(builds) == 1
    assert model_calls == pairs[:1]
    manifest = db_session.exec(
        select(EntityResolutionCheckpoint).where(
            EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_CANDIDATE_INPUT,
            EntityResolutionCheckpoint.producer_run_id == run.id,
        )
    ).one()
    assert manifest.row_count == 2
    if exclude_remaining:
        excluded.add(pairs[1])
    remaining = pairs[:1] if exclude_remaining else pairs
    result = process()
    assert result.fresh_pair_count == len(remaining)
    assert len(builds) == 1
    assert model_calls == remaining
    assert visited == [pairs[0], *remaining]
    # Once the partition is complete, neither retrieval nor scoring runs again.
    assert process().fresh_pair_count == len(remaining)
    assert len(builds) == 1
    assert visited == [pairs[0], *remaining]


def _checkpoint_store(
    session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> tuple[EntityResolutionRun, ResolutionCheckpointStore]:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
    )
    session.add(run)
    session.commit()
    return run, ResolutionCheckpointStore(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        session_factory=session_factory,
        storage=LocalFilesystemBackend(tmp_path),
    )


@pytest.mark.parametrize("orphaned", [False, True])
def test_candidate_input_keeps_the_first_persisted_list(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
    orphaned: bool,
) -> None:
    from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
        _candidate_input,
    )

    run, store = _checkpoint_store(db_session, session_factory, project, tmp_path)
    contract = db_session.get(EntityResolutionContract, run.contract_id)
    digest = "e" * 64
    pair = f"{uuid.uuid4()}:{uuid.uuid4()}"
    payload = {"results": [pair], "stats": {"candidate_pairs_truncated": False}}
    store.save(kind=CHECKPOINT_CANDIDATE_INPUT, input_digest=digest, payload=payload, row_count=1)
    if orphaned:
        manifest = db_session.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.input_digest == digest,
            )
        ).one()
        db_session.delete(manifest)
        db_session.commit()

    def rebuilt():
        assert orphaned
        return SimpleNamespace(pair_keys=[f"{uuid.uuid4()}:{uuid.uuid4()}"], stats={})

    assert _candidate_input(
        store, digest, rebuilt, session=db_session, run=run, contract=contract, lane="embedding"
    ) == ([pair], payload["stats"])


def test_valid_orphaned_codex_checkpoint_is_adopted(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> None:
    run, store = _checkpoint_store(db_session, session_factory, project, tmp_path)
    digest = "c" * 64
    first_payload = {
        "results": {
            "pair": {
                "outcome": "same_entity",
                "confidence": 0.97,
                "rationale": "same school and gender",
            }
        }
    }
    retry_payload = {
        "results": {
            "pair": {
                "outcome": "insufficient_context",
                "confidence": 0.4,
                "rationale": "later nondeterministic retry",
            }
        }
    }
    store.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=first_payload,
        row_count=1,
    )
    manifest = db_session.exec(
        select(EntityResolutionCheckpoint).where(EntityResolutionCheckpoint.input_digest == digest)
    ).one()
    db_session.delete(manifest)
    db_session.commit()

    store.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=retry_payload,
        row_count=1,
    )

    assert store.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) == first_payload
    assert (
        db_session.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.input_digest == digest
            )
        )
        .one()
        .producer_run_id
        == run.id
    )


def test_existing_checkpoint_is_first_valid_writer_wins(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> None:
    _, store = _checkpoint_store(db_session, session_factory, project, tmp_path)
    digest = "d" * 64
    first_payload = {
        "results": {
            "pair": {
                "outcome": "same_entity",
                "confidence": 0.97,
                "rationale": "first valid writer",
            }
        }
    }
    store.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=first_payload,
        row_count=1,
    )

    store.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload={
            "results": {
                "pair": {
                    "outcome": "distinct",
                    "confidence": 0.93,
                    "rationale": "later valid writer",
                }
            }
        },
        row_count=1,
    )

    assert store.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) == first_payload


def test_concurrent_checkpoint_writers_converge_on_one_valid_result(
    engine: Engine,
    tmp_path: Path,
    request: pytest.FixtureRequest,
) -> None:
    def independent_session() -> Session:
        return Session(engine)

    with independent_session() as setup_session:
        owner = User(
            email=f"checkpoint-{uuid.uuid4()}@test.local",
            display_name="Checkpoint test owner",
        )
        setup_session.add(owner)
        setup_session.flush()
        project = Project(name="Concurrent checkpoint project", owner_id=owner.id)
        setup_session.add(project)
        setup_session.flush()
        contract = EntityResolutionContract(
            project_id=project.id,
            entity_type_name="organization",
            version=1,
            enabled=True,
            strategy="deterministic_only",
        )
        setup_session.add(contract)
        setup_session.flush()
        run = EntityResolutionRun(
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status=RESOLUTION_RUN_QUEUED,
        )
        setup_session.add(run)
        setup_session.commit()
        owner_id = owner.id
        project_id = project.id
        contract_id = contract.id
        run_id = run.id

    def cleanup() -> None:
        with independent_session() as cleanup_session:
            manifests = cleanup_session.exec(
                select(EntityResolutionCheckpoint).where(
                    EntityResolutionCheckpoint.producer_run_id == run_id
                )
            ).all()
            for manifest in manifests:
                cleanup_session.delete(manifest)
            cleanup_session.flush()
            for model, identifier in (
                (EntityResolutionRun, run_id),
                (EntityResolutionContract, contract_id),
                (Project, project_id),
                (User, owner_id),
            ):
                row = cleanup_session.get(model, identifier)
                if row is not None:
                    cleanup_session.delete(row)
                    cleanup_session.flush()
            cleanup_session.commit()

    request.addfinalizer(cleanup)
    store = ResolutionCheckpointStore(
        tenant_id=None,
        project_id=project_id,
        run_id=run_id,
        session_factory=independent_session,
        storage=LocalFilesystemBackend(tmp_path),
    )
    other_store = ResolutionCheckpointStore(
        tenant_id=None,
        project_id=project_id,
        run_id=run_id,
        session_factory=independent_session,
        storage=LocalFilesystemBackend(tmp_path),
    )
    digest = "f" * 64
    payloads = [
        {
            "results": {
                "pair": {
                    "outcome": outcome,
                    "confidence": 0.9,
                    "rationale": f"{outcome} writer",
                }
            }
        }
        for outcome in ("same_entity", "distinct")
    ]
    start = Barrier(2)

    def save(store_to_use: ResolutionCheckpointStore, payload: dict) -> None:
        start.wait()
        store_to_use.save(
            kind=CHECKPOINT_CODEX_PACKET,
            input_digest=digest,
            payload=payload,
            row_count=1,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(save, store_to_use, payload)
            for store_to_use, payload in zip((store, other_store), payloads, strict=True)
        ]
        for future in futures:
            future.result()

    assert store.load(kind=CHECKPOINT_CODEX_PACKET, input_digest=digest) in payloads
    with independent_session() as verify_session:
        manifests = verify_session.exec(
            select(EntityResolutionCheckpoint).where(
                EntityResolutionCheckpoint.input_digest == digest
            )
        ).all()
        assert len(manifests) == 1


def test_corrupt_orphaned_checkpoint_is_not_silently_replaced(
    db_session: Session,
    session_factory,
    project: Project,
    tmp_path: Path,
) -> None:
    _, store = _checkpoint_store(db_session, session_factory, project, tmp_path)
    digest = "e" * 64
    payload = {
        "results": {
            "pair": {
                "outcome": "same_entity",
                "confidence": 0.97,
                "rationale": "valid before corruption",
            }
        }
    }
    store.save(
        kind=CHECKPOINT_CODEX_PACKET,
        input_digest=digest,
        payload=payload,
        row_count=1,
    )
    manifest = db_session.exec(
        select(EntityResolutionCheckpoint).where(EntityResolutionCheckpoint.input_digest == digest)
    ).one()
    db_session.delete(manifest)
    db_session.commit()
    next(tmp_path.rglob("*.json.gz")).write_bytes(b"corrupt")

    with pytest.raises(ResolutionCheckpointError, match="unreadable"):
        store.save(
            kind=CHECKPOINT_CODEX_PACKET,
            input_digest=digest,
            payload=payload,
            row_count=1,
        )
