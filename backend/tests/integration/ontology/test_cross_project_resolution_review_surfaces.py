"""Every review surface hides or refuses a cross-project pair the right way.

A cross-project decision names another project's record. The review queue page,
the agent's review band and the corrections export show it only to a reader who
may read that record there. The model judge, the review packages, review-package
imports and specialization never treat it as a merge candidate: it is linked in
the review queue.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlmodel import Session

import backend.api.admin_entity.resolution_run_cross_project as cross_project_reads
import backend.tests.integration.ontology.test_cross_project_resolution as world
from backend.api.admin_entity.resolution_corrections import (
    _decision_entities,
    _export_row,
    _exportable_cross_project_rows,
)
from backend.api.admin_entity.resolution_cross_project_review import (
    accept_cross_project_decision,
)
from backend.api.admin_entity.resolution_run_cross_project import readable_target_projects
from backend.api.admin_entity.resolution_serialization import DecisionAcceptBody
from backend.core.agent.ontology_workspace.resolution_reads import _disclosed_decision_rows
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entity_resolution_decisions import RESOLUTION_DECISION_REJECTED
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    EntityResolutionRun,
)
from backend.modules.ontology.cross_project_resolution.access import (
    NON_ADJUDICATING_STRATEGY_DETAIL,
    CrossProjectRunRefused,
)
from backend.modules.ontology.identity_resolution.component_packages import (
    build_review_component_packages,
)
from backend.modules.ontology.identity_resolution.judge_backlog import _next_batch
from backend.modules.ontology.identity_resolution.review_actions import (
    import_review_action_rows,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidResolutionContractError,
)
from backend.modules.ontology.resolution import list_decisions
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.decision_merge import reject_decision
from backend.modules.ontology.resolution.decision_repair_specialization import (
    validate_specializable_decision,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _SOURCE_CAPS,
    Pair,
    _auth,
    _decisions,
    _execute,
    _links,
    _member,
    _run,
)

pytestmark = pytest.mark.integration

# The two-project world and its fixtures are shared with the run tests.
pair = world.pair
_skip_post_commit_vacuum = world._skip_post_commit_vacuum


def _queued(db_session: Session, w: Pair, session_factory) -> list:
    _execute(db_session, _run(db_session, w, apply=False), session_factory)
    decisions = list(_decisions(db_session, w).values())
    assert len(decisions) == 3
    return decisions


def test_the_queue_page_and_agent_band_show_cross_project_pairs_only_to_target_readers(
    db_session: Session, pair: Pair, session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = pair
    decisions = _queued(db_session, w, session_factory)
    source_only = _auth(_member(db_session, (w.project, _SOURCE_CAPS)))
    both = _auth(_member(db_session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"])))

    assert readable_target_projects(db_session, project_id=w.project.id, user=source_only) == []
    assert readable_target_projects(db_session, project_id=w.project.id, user=both) == [w.hub.id]

    def page(readable: list) -> list:
        return list_decisions(
            db_session,
            tenant_id=w.project.tenant_id,
            project_id=w.project.id,
            readable_target_projects=readable,
        )

    # Filtered before paging, so a reader's page is never cut short by hidden rows.
    assert page([]) == []
    assert {row.id for row in page([w.hub.id])} == {row.id for row in decisions}

    filtered: list[int] = []
    real_filter = cross_project_reads.readable_decisions

    def spy(session: Session, rows: list, *, user) -> list:
        kept = real_filter(session, rows, user=user)
        filtered.append(len(kept))
        return kept

    monkeypatch.setattr(cross_project_reads, "readable_decisions", spy)
    rows, _candidates = _disclosed_decision_rows(
        db_session, w.project.id, decisions, user=source_only
    )
    assert filtered == [0]
    assert rows == []


def test_the_corrections_export_leaves_out_pairs_the_reader_cannot_read_on_the_other_side(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    decisions = _queued(db_session, w, session_factory)
    source_only = _auth(_member(db_session, (w.project, _SOURCE_CAPS)))
    both = _auth(_member(db_session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"])))

    assert _exportable_cross_project_rows(db_session, decisions, user=source_only) == []
    exported = _exportable_cross_project_rows(db_session, decisions, user=both)
    assert {row.id for row in exported} == {row.id for row in decisions}
    entities = _decision_entities(
        db_session, rows=exported, project_id=w.project.id, tenant_id=w.project.tenant_id
    )
    sample = exported[0]
    sample.candidate_entity_snapshot = {"properties": {"note": "removed before export"}}
    snapshot = _export_row(sample, entities=entities)["right"]
    assert snapshot["id"] == str(sample.candidate_entity_id)
    assert snapshot["properties"] == entities[sample.candidate_entity_id].properties


def test_the_judge_and_review_packages_never_take_a_cross_project_pair(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    _queued(db_session, w, session_factory)

    backlog = _next_batch(
        db_session,
        project_id=w.project.id,
        tenant_id=w.project.tenant_id,
        entity_type_name=None,
        limit=50,
    )
    assert backlog == []
    packages = build_review_component_packages(
        db_session, tenant_id=w.project.tenant_id, project_id=w.project.id
    )
    assert packages.packages == []


def test_imports_and_specialization_refuse_a_cross_project_pair(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    decision = _queued(db_session, w, session_factory)[0]

    for action in (
        {"action": "accept_decision", "keeper_entity_id": str(decision.source_entity_id)},
        {"action": "reject_decision"},
    ):
        result = import_review_action_rows(
            db_session,
            rows=[{"decision_id": str(decision.id), **action}],
            project_id=w.project.id,
            tenant_id=w.project.tenant_id,
            apply=True,
        )
        assert result.applied is False
        assert "two projects" in result.errors[0]["error"]

    with pytest.raises(InvalidResolutionDecisionError, match="two projects"):
        validate_specializable_decision(decision)


def test_a_steward_who_is_not_an_admin_links_one_pair_and_rejects_another(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    _queued(db_session, w, session_factory)
    queued = _decisions(db_session, w)
    steward_id = _member(db_session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"]))
    source_only_id = _member(db_session, (w.project, _SOURCE_CAPS))
    ben = queued["Ben Cole"]

    def accept(person) -> object:
        with (
            tenant_scope(w.project.tenant_id),
            principal_scope(AccessPrincipal("user", str(person))),
        ):
            return accept_cross_project_decision(
                db_session,
                decision=ben,
                body=DecisionAcceptBody(keeper_entity_id=ben.source_entity_id),
                user=_auth(person),
                actor_id=person,
                decided_via="api",
            )

    # A steward who cannot read the other project's record does not see the pair.
    with pytest.raises(HTTPException) as hidden:
        accept(source_only_id)
    assert hidden.value.status_code == 404

    result = accept(steward_id)
    assert (result.from_entity_id, result.to_entity_id) == (
        w.io["Ben Cole"].id,
        w.roster["Ben Coles"].id,
    )
    assert (w.io["Ben Cole"].id, w.roster["Ben Coles"].id) in _links(db_session)

    other = next(row for name, row in queued.items() if name != "Ben Cole")
    rejected = reject_decision(
        db_session,
        decision_id=other.id,
        tenant_id=w.project.tenant_id,
        actor_id=steward_id,
    )
    assert (rejected.status, rejected.protected) == (RESOLUTION_DECISION_REJECTED, True)
    assert (other.source_entity_id, other.candidate_entity_id) not in _links(db_session)


def test_an_identifiers_only_contract_cannot_drive_a_cross_project_run(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    queued = _run(db_session, w, apply=True)
    w.contract.strategy = RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
    w.contract.hard_identifier_namespaces = ["email"]
    db_session.add(w.contract)
    db_session.commit()

    # Refused when the run is requested, so no name-blocked pair reaches an adjudicator.
    with pytest.raises(InvalidResolutionContractError, match="cannot drive one"):
        _run(db_session, w, apply=True)
    db_session.rollback()

    # A run queued before the contract changed fails in the worker without linking.
    with pytest.raises(CrossProjectRunRefused):
        _execute(db_session, queued, session_factory)
    db_session.expire_all()
    failed = db_session.get(EntityResolutionRun, queued.id)
    assert failed.status == RESOLUTION_RUN_FAILED
    assert NON_ADJUDICATING_STRATEGY_DETAIL in (failed.error_text or "")
    assert _links(db_session) == set()
    assert _decisions(db_session, w) == {}
