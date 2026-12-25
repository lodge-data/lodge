"""Real-Postgres races for shared generic/materialization claim ownership."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims import claims as claim_service
from backend.modules.ontology.identity_resolution.claims import write_locks
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_identifier_claim_scope_locks,
)
from backend.modules.ontology.identity_resolution.runs import runs as resolution_runs
from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def test_branch_backfill_waits_for_materialization_then_deduplicates(
    owner_engine,
    monkeypatch,
) -> None:
    with Session(owner_engine) as setup:
        user = User(
            email=f"claim-lock-{uuid.uuid4()}@test.invalid",
            display_name="Claim lock",
            hashed_password="x",
            is_active=True,
        )
        setup.add(user)
        setup.flush()
        project = Project(name="Claim lock", owner_id=user.id)
        setup.add(project)
        setup.flush()
        branch = ProjectBranch(
            project_id=project.id,
            name=f"claim-lock-{uuid.uuid4()}",
            clock_at=datetime.now(timezone.utc),
        )
        namespace = IdentityNamespace(name="lock_game_id", display_name="Lock game ID")
        setup.add_all([branch, namespace])
        setup.commit()
        project_id = project.id
        branch_id = branch.id
        namespace_id = namespace.id

    entity = Entity(
        project_id=project_id,
        project_branch_id=branch_id,
        entity_type="lock_game",
        canonical_name="Lock game",
        properties={"lock_game_id": "GAME-1"},
    )
    now = datetime.now(timezone.utc)
    claim = {
        "id": uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": None,
        "project_id": project_id,
        "project_branch_id": branch_id,
        "entity_id": entity.id,
        "entity_type_name": "lock_game",
        "namespace_id": namespace_id,
        "namespace_name": "lock_game_id",
        "raw_value": "GAME-1",
        "normalized_value": "game-1",
        "source_asset_kind": None,
        "source_asset_id": None,
        "source_locator": None,
        "source_materialization_id": None,
        "entity_tabular_contribution_id": None,
        "projection_run_id": None,
        "confidence": 1.0,
        "validation_status": "valid",
        "metadata_json": {"source": "entity.properties.contract_identity"},
    }
    boundary_locked = threading.Event()
    allow_entity_write = threading.Event()
    generic_started = threading.Event()
    generic_finished = threading.Event()
    errors: list[BaseException] = []
    generic_result: list[int] = []
    original_persist_entities = inserts.persist_new_tabular_entities

    def pause_after_boundary_lock(session, *, entities, progress_callback=None):
        boundary_locked.set()
        assert allow_entity_write.wait(timeout=5)
        return original_persist_entities(
            session,
            entities=entities,
            progress_callback=progress_callback,
        )

    monkeypatch.setattr(inserts, "persist_new_tabular_entities", pause_after_boundary_lock)

    def materialize() -> None:
        try:
            with Session(owner_engine) as session, selected_branch_scope(branch_id):
                inserts.persist_materialized_row_inserts(
                    session,
                    MaterializedRows(
                        pending_new_entities=[entity],
                        pending_identifier_claim_values=[claim],
                    ),
                )
                session.commit()
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
            allow_entity_write.set()

    def backfill() -> None:
        try:
            with Session(owner_engine) as session, selected_branch_scope(branch_id):
                generic_started.set()
                generic_result.append(
                    backfill_identifier_claims_for_project(
                        session,
                        tenant_id=None,
                        project_id=project_id,
                        entity_type_name="lock_game",
                        configured_namespaces=("lock_game_id",),
                    )
                )
                session.commit()
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            generic_finished.set()

    materializer = threading.Thread(target=materialize)
    resolver = threading.Thread(target=backfill)
    materializer.start()
    assert boundary_locked.wait(timeout=5)
    resolver.start()
    assert generic_started.wait(timeout=5)
    assert not generic_finished.wait(timeout=0.2)
    allow_entity_write.set()
    materializer.join(timeout=10)
    resolver.join(timeout=10)

    assert not materializer.is_alive()
    assert not resolver.is_alive()
    assert errors == []
    assert generic_result == [0]
    with Session(owner_engine) as verify, selected_branch_scope(branch_id):
        claim_count = verify.exec(
            select(func.count())
            .select_from(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_id) == project_id)
            .where(col(EntityIdentifierClaim.entity_id) == entity.id)
            .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        ).one()
    assert claim_count == 1


def test_materialization_proceeds_after_worker_claim_checkpoint(
    owner_engine,
    monkeypatch,
) -> None:
    with Session(owner_engine) as setup:
        user = User(
            email=f"checkpoint-lock-{uuid.uuid4()}@test.invalid",
            display_name="Checkpoint lock",
            hashed_password="x",
            is_active=True,
        )
        setup.add(user)
        setup.flush()
        project = Project(name="Checkpoint lock", owner_id=user.id)
        setup.add(project)
        setup.flush()
        branch = ProjectBranch(
            project_id=project.id,
            name=f"checkpoint-{uuid.uuid4()}",
            clock_at=datetime.now(timezone.utc),
        )
        namespace = IdentityNamespace(name="checkpoint_id", display_name="Checkpoint ID")
        setup.add_all([branch, namespace])
        setup.commit()
        with selected_branch_scope(branch.id):
            source = Entity(
                project_id=project.id,
                entity_type="checkpoint_game",
                canonical_name="Existing game",
                properties={"checkpoint_id": "GAME-1"},
            )
            contract = EntityResolutionContract(
                project_id=project.id,
                entity_type_name="checkpoint_game",
                version=1,
                enabled=True,
                strategy="deterministic_only",
                hard_identifier_namespaces=["checkpoint_id"],
                weak_identifier_namespaces=[],
                activation_gate_config={
                    "enabled": True,
                    "source_definition_required": False,
                    "fail_on_candidate_truncation": True,
                },
            )
            setup.add_all([source, contract])
            setup.commit()
            contract_id = contract.id
        project_id, branch_id = project.id, branch.id

    later_stage = threading.Event()
    allow_resolver_exit = threading.Event()
    materializer_finished = threading.Event()
    errors: list[BaseException] = []

    def block_after_claim_commit(*_args, **_kwargs) -> None:
        later_stage.set()
        assert allow_resolver_exit.wait(timeout=5)
        raise RuntimeError("stop after durable claim checkpoint")

    monkeypatch.setattr(
        resolution_runs,
        "run_resolution_embedding_preflight",
        block_after_claim_commit,
    )

    def resolve() -> None:
        try:
            with Session(owner_engine) as session, selected_branch_scope(branch_id):
                resolution_runs.run_contract_resolution(
                    session,
                    tenant_id=None,
                    project_id=project_id,
                    contract_id=contract_id,
                    progress=MagicMock(),
                    durable_session_factory=lambda: None,  # type: ignore[arg-type,return-value]
                )
        except RuntimeError as exc:
            if str(exc) != "stop after durable claim checkpoint":
                errors.append(exc)
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    resolver = threading.Thread(target=resolve)
    resolver.start()
    assert later_stage.wait(timeout=10)

    new_entity = Entity(
        project_id=project_id,
        project_branch_id=branch_id,
        entity_type="checkpoint_game",
        canonical_name="Concurrent materialization",
        properties={},
    )

    def materialize() -> None:
        try:
            with Session(owner_engine) as session, selected_branch_scope(branch_id):
                inserts.persist_materialized_row_inserts(
                    session,
                    MaterializedRows(pending_new_entities=[new_entity]),
                )
                session.commit()
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)
        finally:
            materializer_finished.set()

    materializer = threading.Thread(target=materialize)
    materializer.start()
    assert materializer_finished.wait(timeout=2)
    allow_resolver_exit.set()
    materializer.join(timeout=5)
    resolver.join(timeout=5)

    assert errors == []
    with Session(owner_engine) as verify, selected_branch_scope(branch_id):
        assert verify.get(Entity, new_entity.id) is not None
        assert (
            verify.exec(
                select(func.count())
                .select_from(EntityIdentifierClaim)
                .where(col(EntityIdentifierClaim.project_id) == project_id)
                .where(col(EntityIdentifierClaim.revoked_at).is_(None))
            ).one()
            == 1
        )


def test_precommit_failure_releases_transaction_lock_on_rollback(
    owner_engine,
    monkeypatch,
) -> None:
    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    monkeypatch.setattr(
        claim_service,
        "try_backfill_flat_configured_property_claims",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("precommit")),
    )

    with owner_engine.connect() as connection:
        with Session(connection) as failed:
            with selected_branch_scope(branch_id), pytest.raises(RuntimeError, match="precommit"):
                backfill_identifier_claims_for_project(
                    failed,
                    tenant_id=None,
                    project_id=project_id,
                    entity_type_name="lock_failure",
                    configured_namespaces=("missing_namespace",),
                )
            # The writer lock is a bounded try-lock poll, not a blocking wait
            # capped by lock_timeout; a contender gives up after the wait.
            monkeypatch.setattr(write_locks, "CLAIM_WRITE_LOCK_WAIT", timedelta(milliseconds=300))
            monkeypatch.setattr(write_locks, "CLAIM_WRITE_LOCK_POLL", timedelta(milliseconds=50))
            with Session(owner_engine) as contender:
                with pytest.raises(TimeoutError, match="identifier claim write lock"):
                    acquire_identifier_claim_scope_locks(
                        contender,
                        {(None, project_id, branch_id)},
                    )
            failed.rollback()

        with Session(owner_engine) as released_contender:
            acquire_identifier_claim_scope_locks(
                released_contender,
                {(None, project_id, branch_id)},
            )
