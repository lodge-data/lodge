"""One source record denotes one target: a name shared by several targets is not identity.

The world is the run tests' two projects (``project`` matched into ``hub``, the
roster) with a judge that calls every identical-name pair ``same_entity``. A
roster with two people named Ana Ruiz must not get the private project's Ana Ruiz
linked to both, and a retraction removes such links a run applied earlier,
leaving every person's link alone.
"""

from __future__ import annotations

import contextlib
import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session, col, select
from starlette.requests import Request

import backend.api.admin_entity.resolution_cross_project_retraction as retraction_route
import backend.tests.integration.ontology.test_cross_project_resolution as world
from backend.api.admin_entity.resolution_cross_project_review import (
    accept_cross_project_decision,
)
from backend.api.admin_entity.resolution_serialization import DecisionAcceptBody
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    AUTO_APPLIED_DISPOSITION,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.modules.ontology.cross_project_resolution.access import link_type
from backend.modules.ontology.cross_project_resolution.links import (
    create_link,
    record_pair_decision,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY, PairResolution
from backend.modules.ontology.resolution import helpers
from backend.modules.ontology.resolution.decision_proposals import resolution_pair_key
from backend.tests.integration.ontology.test_cross_project_resolution import (
    LINK,
    Pair,
    _auth,
    _execute,
    _links,
    _run,
)
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.cross_project_world import add_entity

pytestmark = pytest.mark.integration

pair = world.pair
_skip_post_commit_vacuum = world._skip_post_commit_vacuum


def _pair_decisions(
    session: Session, w: Pair, source: Entity
) -> dict[uuid.UUID, EntityResolutionDecision]:
    rows = session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == w.project.id,
            col(EntityResolutionDecision.source_entity_id) == source.id,
        )
    ).all()
    return {row.candidate_entity_id: row for row in rows}


def _second_ana(session: Session, w: Pair) -> Entity:
    """Another roster person named Ana Ruiz: a different human who shares the name."""

    other = add_entity(session, w.hub, "Ana Ruiz", "person")
    session.commit()
    return other


def test_a_source_with_two_same_name_targets_is_held_for_review_and_a_unique_match_links(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    other_ana = _second_ana(db_session, w)

    run = _execute(db_session, _run(db_session, w), session_factory)

    assert run.status == "completed", run.error_text
    # Cara Diaz has one roster namesake: still linked. Ana Ruiz has two: neither.
    assert _links(db_session) == {(w.io["Cara Diaz"].id, w.roster["Cara Diaz"].id)}
    held = _pair_decisions(db_session, w, w.io["Ana Ruiz"])
    assert set(held) == {w.roster["Ana Ruiz"].id, other_ana.id}
    for target, decision in held.items():
        assert decision.status == RESOLUTION_DECISION_PROPOSED
        assert decision.predicted_outcome == SAME_ENTITY
        assert decision.prediction_metadata["held_for_review"] == "ambiguous_target"
        assert decision.prediction_metadata["competing_target_ids"] == [
            str(other) for other in held if other != target
        ]
    assert run.counts["ambiguous_sources_held_for_review"] == 1
    assert run.counts["links_created"] == 1

    rerun = _execute(db_session, _run(db_session, w), session_factory)
    assert rerun.counts["links_created"] == 0
    assert _links(db_session) == {(w.io["Cara Diaz"].id, w.roster["Cara Diaz"].id)}


def test_a_new_namesake_beside_an_existing_link_is_held_and_not_linked(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    first = _execute(db_session, _run(db_session, w), session_factory)
    assert first.counts["links_created"] == 2
    linked = set(_links(db_session))
    other_ana = _second_ana(db_session, w)

    second = _execute(db_session, _run(db_session, w), session_factory)

    assert second.status == "completed", second.error_text
    assert second.counts["links_created"] == 0
    assert _links(db_session) == linked
    newcomer = _pair_decisions(db_session, w, w.io["Ana Ruiz"])[other_ana.id]
    assert newcomer.status == RESOLUTION_DECISION_PROPOSED
    assert newcomer.prediction_metadata["competing_target_ids"] == [str(w.roster["Ana Ruiz"].id)]


def test_a_source_in_an_oversized_block_is_never_linked_automatically(
    db_session: Session, pair: Pair, session_factory
) -> None:
    w = pair
    # Same normalized name, judged a different person: only one same_entity verdict,
    # but the run could not compare Ana with every target sharing her name.
    add_entity(db_session, w.hub, "ana ruiz.", "person")
    w.contract.splink_blocking_config = {**w.contract.splink_blocking_config, "max_block_size": 2}
    db_session.commit()

    run = _execute(db_session, _run(db_session, w), session_factory)

    assert run.status == "completed", run.error_text
    assert (w.io["Ana Ruiz"].id, w.roster["Ana Ruiz"].id) not in _links(db_session)
    decision = _pair_decisions(db_session, w, w.io["Ana Ruiz"])[w.roster["Ana Ruiz"].id]
    assert decision.status == RESOLUTION_DECISION_PROPOSED
    assert decision.prediction_metadata["held_for_review"] == "oversized_block"
    assert run.counts["sources_in_oversized_blocks"] == 1


def _legacy_link(session: Session, w: Pair, source: Entity, target: Entity, run_id: uuid.UUID):
    """What a run did before the guard: link and close the pair as auto-applied."""

    link = link_type(
        session,
        source_project_id=w.project.id,
        target_project_id=w.hub.id,
        relationship_type=LINK,
        entity_type_name="person",
    )
    create_link(
        session,
        tenant_id=w.project.tenant_id,
        project_id=w.project.id,
        source_entity_id=source.id,
        target_entity_id=target.id,
        link=link,
        actor_id=w.project.owner_id,
        metadata={"resolution_run_id": str(run_id)},
    )
    key = resolution_pair_key(source.id, target.id)
    existing = helpers.decisions_for_pairs(
        session,
        tenant_id=w.project.tenant_id,
        project_id=w.project.id,
        entity_type_name="person",
        pair_keys=[key],
    )
    record_pair_decision(
        session,
        run_id=run_id,
        source=source,
        target=target,
        existing=existing.get(key),
        keyspace="person",
        evidence_value="blocked by sql_blocks",
        resolution=PairResolution(SAME_ENTITY, 0.97),
        metadata={"target_project_id": str(w.hub.id), "link_relationship_type": LINK},
        linked=True,
    )
    session.commit()


@contextlib.contextmanager
def _same_session(session: Session):
    yield session


def _retract(
    session: Session,
    w: Pair,
    monkeypatch: pytest.MonkeyPatch,
    *,
    dry_run: bool,
    user: AuthUser | None = None,
) -> retraction_route.AmbiguousLinkRetractionRead:
    monkeypatch.setattr(retraction_route, "get_session", lambda: _same_session(session))
    request = Request({"type": "http", "method": "POST", "headers": [], "client": None})
    acting = principal_scope(AccessPrincipal("user", str(w.project.owner_id)))
    with tenant_scope(w.project.tenant_id), acting:
        return retraction_route.retract_ambiguous_cross_project_links(
            retraction_route.AmbiguousLinkRetractionBody(
                project_id=w.project.id,
                target_project_id=w.hub.id,
                link_relationship_type=LINK,
                dry_run=dry_run,
            ),
            request,
            user=user or _auth(w.project.owner_id, admin=True),
            branch_id=None,
        )


def test_retraction_removes_only_machine_links_of_ambiguous_sources_and_reruns_keep_them_out(
    db_session: Session, pair: Pair, session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = pair
    dana, dana_roster = (
        add_entity(db_session, w.project, "Dana Fox", "person"),
        add_entity(db_session, w.hub, "Dana Fox", "person"),
    )
    db_session.commit()
    queued = _execute(db_session, _run(db_session, w, apply=False), session_factory)
    # A person links Cara to her roster record.
    cara_proposal = _pair_decisions(db_session, w, w.io["Cara Diaz"])[w.roster["Cara Diaz"].id]
    with (
        tenant_scope(w.project.tenant_id),
        principal_scope(AccessPrincipal("user", str(w.project.owner_id))),
    ):
        accept_cross_project_decision(
            db_session,
            decision=cara_proposal,
            body=DecisionAcceptBody(keeper_entity_id=w.io["Cara Diaz"].id),
            user=_auth(w.project.owner_id, admin=True),
            actor_id=w.project.owner_id,
            decided_via="api",
        )
    # Before the guard, runs linked each source to every namesake.
    other_ana = _second_ana(db_session, w)
    other_cara = add_entity(db_session, w.hub, "Cara Diaz", "person")
    db_session.commit()
    _legacy_link(db_session, w, w.io["Ana Ruiz"], w.roster["Ana Ruiz"], queued.id)
    _legacy_link(db_session, w, w.io["Ana Ruiz"], other_ana, queued.id)
    _legacy_link(db_session, w, w.io["Cara Diaz"], other_cara, queued.id)
    _legacy_link(db_session, w, dana, dana_roster, queued.id)
    before = set(_links(db_session))
    machine_ambiguous = {
        (w.io["Ana Ruiz"].id, w.roster["Ana Ruiz"].id),
        (w.io["Ana Ruiz"].id, other_ana.id),
        (w.io["Cara Diaz"].id, other_cara.id),
    }

    preview = _retract(db_session, w, monkeypatch, dry_run=True)

    assert {(r.source_entity_id, r.target_entity_id) for r in preview.retractions} == (
        machine_ambiguous
    )
    assert (preview.source_count, preview.link_count) == (2, 3)
    assert set(_links(db_session)) == before

    applied = _retract(db_session, w, monkeypatch, dry_run=False)

    assert applied.link_count == 3
    db_session.expire_all()
    remaining = set(_links(db_session))
    assert remaining == before - machine_ambiguous
    # The person's link and a unique machine link stay.
    assert (w.io["Cara Diaz"].id, w.roster["Cara Diaz"].id) in remaining
    assert (dana.id, dana_roster.id) in remaining
    person = _pair_decisions(db_session, w, w.io["Cara Diaz"])[w.roster["Cara Diaz"].id]
    assert person.status == RESOLUTION_DECISION_REJECTED and person.protected
    assert person.resolution_disposition != AUTO_APPLIED_DISPOSITION
    for source, target in machine_ambiguous:
        reopened = _pair_decisions(db_session, w, db_session.get(Entity, source))[target]
        assert reopened.status == RESOLUTION_DECISION_PROPOSED
        assert not reopened.protected and reopened.resolved_outcome is None
        assert reopened.prediction_metadata["held_for_review"] == "ambiguous_target"
    assert _retract(db_session, w, monkeypatch, dry_run=True).retractions == []

    rerun = _execute(db_session, _run(db_session, w), session_factory)

    assert rerun.status == "completed", rerun.error_text
    assert rerun.counts["links_created"] == 0
    assert set(_links(db_session)) == remaining


def test_retraction_needs_identity_resolution_configure_on_the_source(
    db_session: Session, pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = pair
    reader = world._member(
        db_session, (w.project, ["ontology.data.read"]), (w.hub, ["ontology.data.read"])
    )

    with pytest.raises(HTTPException) as refused:
        _retract(db_session, w, monkeypatch, dry_run=True, user=_auth(reader))

    assert refused.value.status_code in (403, 404)


def test_retraction_on_a_branch_removes_the_branch_links_and_leaves_main_alone(
    db_session: Session, pair: Pair, session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = pair
    main_run = _execute(db_session, _run(db_session, w), session_factory)
    main_links = set(_links(db_session))
    assert main_run.counts["links_created"] == 2
    branch = new_branch(db_session, w.project)
    other_cara = add_entity(db_session, w.hub, "Cara Diaz", "person")
    db_session.commit()
    with selected_branch_scope(branch.id):
        queued = _execute(db_session, _run(db_session, w, apply=False), session_factory)
        _legacy_link(db_session, w, w.io["Cara Diaz"], other_cara, queued.id)
        # The branch sees Main's Cara link beside its own run's second Cara link.
        assert (w.io["Cara Diaz"].id, other_cara.id) in _links(db_session)

        applied = _retract(db_session, w, monkeypatch, dry_run=False)

        assert applied.project_branch_id == branch.id
        assert [(r.source_entity_id, r.target_entity_id) for r in applied.retractions] == [
            (w.io["Cara Diaz"].id, other_cara.id)
        ]
        db_session.expire_all()
        assert set(_links(db_session)) == main_links
        rerun = _execute(db_session, _run(db_session, w), session_factory)
        assert rerun.counts["links_created"] == 0
        assert set(_links(db_session)) == main_links
    assert set(_links(db_session)) == main_links
