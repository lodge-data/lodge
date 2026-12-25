from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.runs.runs as identity_resolution_runs
from backend.core.public_errors import INTERNAL, NO_CONNECTION
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_failed_resolution_run,
)


def test_failed_resolution_run_persistence_skips_rolled_back_contract(
    db_session: Session,
    project: Project,
) -> None:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="sql_deterministic",
    )
    db_session.add(run)
    db_session.flush()

    persist_failed_resolution_run(db_session, run=run, error=RuntimeError("boom"))

    assert db_session.get(EntityResolutionRun, run.id) is None


def test_failed_resolution_run_persistence_updates_durable_run(
    db_session: Session,
    project: Project,
) -> None:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="sql_deterministic",
    )
    db_session.add(run)
    db_session.commit()

    persist_failed_resolution_run(db_session, run=run, error=RuntimeError("boom"))

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_FAILED
    assert persisted.error_text == INTERNAL
    failure = persisted.metadata_json["failure"]
    assert (failure["type"], failure["message"]) == ("RuntimeError", "boom")


def _durable_running_run(db_session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="llm_judge",
    )
    db_session.add(run)
    db_session.commit()
    return run


def test_pool_timeout_is_stored_as_a_plain_sentence_with_the_detail_in_metadata(
    db_session: Session,
    project: Project,
) -> None:
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    run = _durable_running_run(db_session, project)
    error = PoolTimeout(
        "QueuePool limit of size 1 overflow 0 reached, connection timed out, timeout 10.00",
        code="3o7r",
    )

    persist_failed_resolution_run(db_session, run=run, error=error)

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.error_text == NO_CONNECTION
    failure = persisted.metadata_json["failure"]
    assert failure["type"] == "TimeoutError"
    assert "QueuePool limit of size 1" in failure["message"]


def test_lodge_errors_written_for_people_are_stored_as_written(
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.ontology.identity_resolution.types_constants import (
        InvalidResolutionContractError,
    )

    run = _durable_running_run(db_session, project)
    message = "resolution contract is not active for this project"

    persist_failed_resolution_run(
        db_session, run=run, error=InvalidResolutionContractError(message)
    )

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.error_text == message


def test_resolution_failure_persists_after_aborted_transaction(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Publication {index}",
            aliases=[],
            properties={"doi": "10.1000/scale-failure"},
            mention_count=1,
        )
        for index in range(2)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    namespace = next(
        row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if row.name == "doi"
    )
    db_session.add_all([*entities, contract])
    db_session.flush()
    db_session.add_all(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="publication",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="10.1000/scale-failure",
            normalized_value="10.1000/scale-failure",
            validation_status="valid",
        )
        for entity in entities
    )
    db_session.commit()

    def abort_transaction(*args, **kwargs) -> int:  # noqa: ARG001
        db_session.execute(text("select * from missing_identity_resolution_failure_table"))
        return 0

    monkeypatch.setattr(
        identity_resolution_runs, "write_streamed_hard_identifier_run_decisions", abort_transaction
    )

    with pytest.raises(ProgrammingError):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
        )

    failed_runs = db_session.exec(
        select(EntityResolutionRun).where(col(EntityResolutionRun.project_id) == project.id)
    ).all()
    assert len(failed_runs) == 1
    failed_run = failed_runs[0]
    assert failed_run.status == RESOLUTION_RUN_FAILED
    assert failed_run.entity_type_name == "publication"
    assert failed_run.contract_id == contract.id
    assert failed_run.completed_at is not None
    assert "missing_identity_resolution_failure_table" in (failed_run.error_text or "")
    assert "select *" not in (failed_run.error_text or "").lower()


def test_worker_claim_checkpoint_survives_later_failure_and_retries_idempotently(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Durable DOI",
        aliases=[],
        properties={"doi": "10.1000/durable"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    db_session.add_all([entity, contract])
    db_session.commit()
    progress = MagicMock()
    monkeypatch.setattr(
        identity_resolution_runs,
        "run_resolution_embedding_preflight",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("after claims")),
    )

    with pytest.raises(RuntimeError, match="after claims"):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            progress=progress,
            durable_session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        )

    claims = db_session.exec(
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.entity_id) == entity.id)
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
    ).all()
    assert len(claims) == 1
    progress.checkpoint.assert_called_once()
    assert (
        ir.backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
        )
        == 0
    )


def test_failed_persistence_honours_in_flight_operator_cancel(
    db_session: Session,
    project: Project,
) -> None:
    """A statement interrupted from outside is still an operator cancel.

    Cancel flips the row to ``cancelling`` while the worker is inside one long
    statement and cannot observe it. The eventual ``pg_cancel_backend`` surfaces
    as a driver error, which must not record the run as ``failed``. The durable status wins.
    """

    from backend.models.knowledge.identity_resolution import (
        RESOLUTION_RUN_CANCELLED,
        RESOLUTION_RUN_CANCELLING,
    )

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_CANCELLING,
        engine="sql_deterministic",
    )
    db_session.add(run)
    db_session.commit()

    persist_failed_resolution_run(
        db_session,
        run=run,
        error=RuntimeError("canceling statement due to user request"),
    )

    persisted = db_session.get(EntityResolutionRun, run.id)
    assert persisted is not None
    assert persisted.status == RESOLUTION_RUN_CANCELLED
    assert persisted.error_text is None
    assert persisted.completed_at is not None
    assert (
        "canceling statement due to user request"
        in (persisted.metadata_json["cancel_interrupted_error"])
    )
