from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.non_discriminative import (
    DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE,
    non_discriminative_entity_ids,
    non_discriminative_min_degree,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run


def test_degree_identifies_a_name_that_cannot_discriminate(
    db_session: Session,
    project: Project,
) -> None:
    """An entity uncertain against many others is the one to withhold.

    "classified message" against 6 different things is not 6 hard questions --
    it is one name carrying no identifying information.
    """

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    hub = _entity(db_session, project, "classified message")
    specific = _entity(db_session, project, "Warren Commission")
    others = [_entity(db_session, project, f"Other {i}") for i in range(6)]
    for other in others:
        _uncertain(db_session, project, run, hub, other)
    # The specific name is uncertain against only one thing.
    _uncertain(db_session, project, run, specific, others[0])
    db_session.commit()

    hubs = non_discriminative_entity_ids(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name="organization",
        min_degree=5,
    )
    assert hub.id in hubs
    assert specific.id not in hubs


def test_only_uncertain_review_rows_count_toward_degree(
    db_session: Session,
    project: Project,
) -> None:
    """A decided pair is not evidence that a name fails to discriminate."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    hub = _entity(db_session, project, "Warren Commission")
    others = [_entity(db_session, project, f"Other {i}") for i in range(6)]
    for other in others:
        # Auto-merged, not uncertain: the adjudicator was decisive here.
        _candidate(
            db_session,
            project,
            run,
            hub,
            other,
            action=RESOLUTION_CANDIDATE_AUTO_MERGE,
            outcome="same_entity",
        )
    db_session.commit()

    assert (
        non_discriminative_entity_ids(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type_name="organization",
            min_degree=5,
        )
        == set()
    )


def test_min_degree_is_contract_policy_and_zero_disables(
    db_session: Session,
    project: Project,
) -> None:
    default_contract = make_contract(db_session, project, persist=False)
    assert non_discriminative_min_degree(default_contract) == (
        DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE
    )

    tuned = make_contract(
        db_session,
        project,
        persist=False,
        metadata_json={"judge_non_discriminative_min_degree": 100},
    )
    assert non_discriminative_min_degree(tuned) == 100

    # Unparseable policy falls back rather than silently spending on the judge.
    broken = make_contract(
        db_session,
        project,
        persist=False,
        metadata_json={"judge_non_discriminative_min_degree": "not-a-number"},
    )
    assert non_discriminative_min_degree(broken) == DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE

    off = make_contract(
        db_session,
        project,
        persist=False,
        metadata_json={"judge_non_discriminative_min_degree": 0},
    )
    assert non_discriminative_min_degree(off) == 0
    assert (
        non_discriminative_entity_ids(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type_name="organization",
            min_degree=0,
        )
        == set()
    )


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _uncertain(db_session, project, run, a: Entity, b: Entity) -> None:
    _candidate(
        db_session,
        project,
        run,
        a,
        b,
        action=RESOLUTION_CANDIDATE_REVIEW,
        outcome="insufficient_context",
    )


def _candidate(db_session, project, run, a: Entity, b: Entity, *, action, outcome) -> None:
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=run.contract_id,
            contract_version=run.contract_version,
            entity_type_name="organization",
            pair_key=":".join(sorted([str(a.id), str(b.id)])),
            source_entity_id=a.id,
            candidate_entity_id=b.id,
            source_kind="test",
            score=0.5,
            action=action,
            evidence={"outcome": outcome},
        )
    )
    db_session.flush()
