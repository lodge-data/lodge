"""A changed resolution policy is applied without waiting for new data.

The recovery tick compares each automatic contract with the type's latest root
run. A newer contract version, or (for probabilistic contracts) a newer FS
revision with stale rejections still live, requests one run. These tests pin
the triggers, the cases that request nothing, that each change requests at most
one run even when that run cannot start, and that the tick promotes what it
requests.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BINARY_FS_REVISION_METADATA_KEY,
    BINARY_FS_SCORER_REVISION,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)
from backend.modules.ontology.identity_resolution.runs import (
    automatic_run_promotion,
    automatic_runs,
)
from backend.modules.ontology.identity_resolution.runs.policy_change_requests import (
    CONTRACT_CHANGED,
    FS_REVISION_CHANGED,
    POLICY_CHANGE_TRIGGER,
    request_runs_for_policy_changes,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

pytestmark = pytest.mark.unit

PERSON = "person"
PUBLICATION = "publication"


@pytest.fixture(autouse=True)
def _llm_judge_served(monkeypatch: pytest.MonkeyPatch) -> None:
    """Probabilistic contracts validate against an adjudicator: the LLM judge."""

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)


def _deterministic_contract(
    session: Session, project: Project, *, version: int = 1
) -> EntityResolutionContract:
    return _save(
        session,
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=PUBLICATION,
            version=version,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["doi"],
            weak_identifier_namespaces=[],
            activation_gate_config={
                "enabled": True,
                "source_definition_required": False,
                "fail_on_candidate_truncation": True,
            },
        ),
    )


def _probabilistic_contract(session: Session, project: Project) -> EntityResolutionContract:
    return _save(
        session,
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=PERSON,
            version=1,
            enabled=True,
            strategy="probabilistic_auto",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            cannot_link_rules=[],
            splink_blocking_config={
                "allow_sql_only_blocking": True,
                "blocking_rules": ["name_trigram"],
                "name_trigram_threshold": 0.3,
                "max_block_size": 10,
                "max_candidate_pairs": 100,
            },
            activation_gate_config={
                "enabled": True,
                "source_definition_required": False,
                "fail_on_candidate_truncation": True,
            },
        ),
    )


def _save(session: Session, row: Any) -> Any:
    session.add(row)
    session.commit()
    return row


def _supersede(
    session: Session, project: Project, contract: EntityResolutionContract
) -> EntityResolutionContract:
    contract.enabled = False
    _save(session, contract)
    return _deterministic_contract(session, project, version=contract.version + 1)


def _entity(session: Session, project: Project, *, entity_type: str, name: str) -> Entity:
    return _save(
        session,
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
        ),
    )


def _finished_run(
    session: Session, contract: EntityResolutionContract, *, status: str = RESOLUTION_RUN_COMPLETED
) -> EntityResolutionRun:
    """A run requested the normal way, so it records its contract and FS revision."""

    run = create_queued_resolution_run(
        session,
        tenant_id=contract.tenant_id,
        project_id=contract.project_id,
        contract_id=contract.id,
    )
    run.status = status
    run.started_at = run.created_at
    run.completed_at = utcnow()
    return _save(session, run)


def _run_before_revisions_were_recorded(
    session: Session, contract: EntityResolutionContract
) -> EntityResolutionRun:
    return _save(
        session,
        EntityResolutionRun(
            tenant_id=contract.tenant_id,
            project_id=contract.project_id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status=RESOLUTION_RUN_COMPLETED,
            engine="llm_judge",
            started_at=utcnow(),
            completed_at=utcnow(),
            metadata_json={},
        ),
    )


def _stale_fs_rejection(
    session: Session,
    contract: EntityResolutionContract,
    run: EntityResolutionRun,
    left: Entity,
    right: Entity,
) -> EntityResolutionDecision:
    source_id, candidate_id = sorted((left.id, right.id), key=str)
    return _save(
        session,
        EntityResolutionDecision(
            tenant_id=contract.tenant_id,
            project_id=contract.project_id,
            entity_type_name=contract.entity_type_name,
            pair_key=f"{source_id}:{candidate_id}",
            source_entity_id=source_id,
            candidate_entity_id=candidate_id,
            source_kind="binary_fs_reject",
            evidence_label="distinct",
            evidence_value="Fellegi-Sunter",
            status="rejected",
            protected=False,
            resolution_run_id=run.id,
            predicted_outcome="distinct",
            predicted_confidence=1.0,
            prediction_metadata={"scoring_backend": RESOLUTION_ENGINE_PROBABILISTIC_FS},
            resolution_disposition="auto_applied",
        ),
    )


def _runs(session: Session, project: Project, status: str) -> list[EntityResolutionRun]:
    session.expire_all()
    return list(
        session.exec(
            select(EntityResolutionRun)
            .where(col(EntityResolutionRun.project_id) == project.id)
            .where(col(EntityResolutionRun.status) == status)
            .order_by(col(EntityResolutionRun.created_at))
        ).all()
    )


def _trigger(run: EntityResolutionRun) -> dict[str, Any]:
    return run.metadata_json[REQUESTED_METADATA_KEY]["trigger"]


def test_every_run_records_the_fs_revision_it_was_requested_under(
    db_session: Session, project: Project
) -> None:
    contract = _deterministic_contract(db_session, project)

    run = create_queued_resolution_run(
        db_session, tenant_id=project.tenant_id, project_id=project.id, contract_id=contract.id
    )

    assert run.metadata_json[BINARY_FS_REVISION_METADATA_KEY] == str(BINARY_FS_SCORER_REVISION)


def test_a_new_contract_version_requests_one_run(db_session: Session, project: Project) -> None:
    first = _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")
    previous = _finished_run(db_session, first)
    second = _supersede(db_session, project, first)

    requested = request_runs_for_policy_changes(db_session)

    (pending,) = _runs(db_session, project, RESOLUTION_RUN_PENDING)
    assert requested == [pending.id]
    assert pending.contract_id == second.id
    assert _trigger(pending) == {
        "kind": POLICY_CHANGE_TRIGGER,
        "changes": [CONTRACT_CHANGED],
        "previous_run_id": str(previous.id),
    }
    assert request_runs_for_policy_changes(db_session) == []

    pending.status = RESOLUTION_RUN_COMPLETED
    pending.started_at = pending.created_at
    _save(db_session, pending)

    assert request_runs_for_policy_changes(db_session) == []


def test_a_run_that_failed_under_the_new_contract_is_not_retried(
    db_session: Session, project: Project
) -> None:
    first = _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")
    _finished_run(db_session, first)
    second = _supersede(db_session, project, first)
    _finished_run(db_session, second, status=RESOLUTION_RUN_FAILED)

    assert request_runs_for_policy_changes(db_session) == []


def test_a_type_never_resolved_is_not_started_by_the_sweep(
    db_session: Session, project: Project
) -> None:
    _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")

    assert request_runs_for_policy_changes(db_session) == []
    assert _runs(db_session, project, RESOLUTION_RUN_PENDING) == []


def test_a_contract_change_with_no_live_entities_requests_nothing(
    db_session: Session, project: Project
) -> None:
    first = _deterministic_contract(db_session, project)
    retired = _entity(db_session, project, entity_type=PUBLICATION, name="Retracted")
    _finished_run(db_session, first)
    retired.archived_at = utcnow()
    _save(db_session, retired)
    _supersede(db_session, project, first)

    assert request_runs_for_policy_changes(db_session) == []


def test_an_older_fs_revision_with_live_stale_rejections_requests_a_run(
    db_session: Session, project: Project
) -> None:
    contract = _probabilistic_contract(db_session, project)
    left = _entity(db_session, project, entity_type=PERSON, name="Theo Varniger")
    right = _entity(db_session, project, entity_type=PERSON, name="Theo Varninger")
    previous = _run_before_revisions_were_recorded(db_session, contract)
    _stale_fs_rejection(db_session, contract, previous, left, right)

    requested = request_runs_for_policy_changes(db_session)

    (pending,) = _runs(db_session, project, RESOLUTION_RUN_PENDING)
    assert requested == [pending.id]
    assert _trigger(pending)["changes"] == [FS_REVISION_CHANGED]


def test_an_older_fs_revision_with_no_stale_rejections_requests_nothing(
    db_session: Session, project: Project
) -> None:
    contract = _probabilistic_contract(db_session, project)
    _entity(db_session, project, entity_type=PERSON, name="Theo Varniger")
    _run_before_revisions_were_recorded(db_session, contract)

    assert request_runs_for_policy_changes(db_session) == []


def test_stale_rejections_after_a_run_under_the_current_revision_request_nothing(
    db_session: Session, project: Project
) -> None:
    contract = _probabilistic_contract(db_session, project)
    left = _entity(db_session, project, entity_type=PERSON, name="Theo Varniger")
    right = _entity(db_session, project, entity_type=PERSON, name="Theo Varninger")
    previous = _run_before_revisions_were_recorded(db_session, contract)
    _stale_fs_rejection(db_session, contract, previous, left, right)
    _finished_run(db_session, contract)

    assert request_runs_for_policy_changes(db_session) == []


def test_a_deterministic_contract_never_runs_for_an_fs_revision(
    db_session: Session, project: Project
) -> None:
    contract = _deterministic_contract(db_session, project)
    left = _entity(db_session, project, entity_type=PUBLICATION, name="Paper A")
    right = _entity(db_session, project, entity_type=PUBLICATION, name="Paper B")
    previous = _run_before_revisions_were_recorded(db_session, contract)
    _stale_fs_rejection(db_session, contract, previous, left, right)

    assert request_runs_for_policy_changes(db_session) == []


def test_a_request_that_cannot_start_is_recorded_once_as_a_failed_run(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")
    _finished_run(db_session, first)
    second = _supersede(db_session, project, first)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise InvalidResolutionContractError("authorize this resolution setup first")

    monkeypatch.setattr(automatic_runs, "create_queued_resolution_run", refuse)

    assert request_runs_for_policy_changes(db_session) == []
    assert request_runs_for_policy_changes(db_session) == []

    (failed,) = _runs(db_session, project, RESOLUTION_RUN_FAILED)
    assert failed.contract_id == second.id
    assert failed.error_text == "authorize this resolution setup first"
    assert failed.metadata_json[BINARY_FS_REVISION_METADATA_KEY] == str(BINARY_FS_SCORER_REVISION)
    assert _trigger(failed)["changes"] == [CONTRACT_CHANGED]
    assert _runs(db_session, project, RESOLUTION_RUN_PENDING) == []


def test_one_failing_contract_does_not_stop_the_sweep(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.identity_resolution.runs import policy_change_requests

    first = _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")
    _finished_run(db_session, first)
    _supersede(db_session, project, first)
    probabilistic = _probabilistic_contract(db_session, project)
    left = _entity(db_session, project, entity_type=PERSON, name="Theo Varniger")
    right = _entity(db_session, project, entity_type=PERSON, name="Theo Varninger")
    previous = _run_before_revisions_were_recorded(db_session, probabilistic)
    _stale_fs_rejection(db_session, probabilistic, previous, left, right)
    checked = policy_change_requests._request_if_policy_changed

    def fail_for_publications(session: Session, *, contract: EntityResolutionContract, **kwargs):
        if contract.entity_type_name == PUBLICATION:
            raise RuntimeError("boom")
        return checked(session, contract=contract, **kwargs)

    monkeypatch.setattr(policy_change_requests, "_request_if_policy_changed", fail_for_publications)

    requested = request_runs_for_policy_changes(db_session)

    (pending,) = _runs(db_session, project, RESOLUTION_RUN_PENDING)
    assert requested == [pending.id]
    assert pending.entity_type_name == PERSON


def test_the_recovery_tick_promotes_what_the_sweep_requests(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.ops.tasks.system.entity_resolution_recovery import (
        run_scheduled_entity_resolution_recovery,
    )

    first = _deterministic_contract(db_session, project)
    _entity(db_session, project, entity_type=PUBLICATION, name="Attention Is All You Need")
    _finished_run(db_session, first)
    _supersede(db_session, project, first)
    sent: list[uuid.UUID] = []
    monkeypatch.setattr(
        automatic_run_promotion,
        "dispatch_resolution_run",
        lambda run_id, *, project_branch_id: sent.append(run_id),
    )
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **kwargs: None,
    )

    run_scheduled_entity_resolution_recovery(db_session)

    (queued,) = _runs(db_session, project, RESOLUTION_RUN_QUEUED)
    assert sent == [queued.id]
    assert _trigger(queued)["kind"] == POLICY_CHANGE_TRIGGER
