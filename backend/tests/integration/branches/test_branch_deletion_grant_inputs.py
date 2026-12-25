"""Removing a governed link in a branch is admitted by the requesting person's authority.

The private project has an enabled grant rule that follows its cross-project
link type, so every link is a protected access input and the branch ledger row
that drops or tombstones one is guarded in the database
(``guard_branch_access_input``). A signed-in request that removes a link, through
the ambiguous-link retraction or the generic relationship delete, must succeed
for a person who holds the grant authority and stay refused for one who does
not, on Main and in a branch, for a link the branch created and for a Main link
the branch hides. Main is never touched by a branch removal.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select
from starlette.requests import Request

import backend.api.admin_entity.resolution_cross_project_retraction as retraction_route
import backend.api.ontology.relationship_deletes as delete_route
from backend.core.middleware.principal_context import (
    request_principal_scope,
    set_request_principal,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import EntityRelationship
from backend.models.project_branches import ProjectBranchChange
from backend.modules.ontology.cross_project_resolution.access import link_type
from backend.modules.ontology.cross_project_resolution.links import create_link
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _SOURCE_CAPS,
    LINK,
    Pair,
    _auth,
    _execute,
    _links,
    _member,
    _run,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _skip_post_commit_vacuum as _skip_post_commit_vacuum,
)
from backend.tests.integration.ontology.test_cross_project_resolution import pair as pair
from backend.tests.integration.ontology.test_cross_project_resolution_ambiguity import _legacy_link
from backend.tests.integration.ontology.test_cross_project_resolution_grant_inputs import (
    govern_links_by_grant,
)
from backend.tests.integration.ontology.test_cross_project_resolution_restricted import (
    db_session as db_session,
)
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.cross_project_world import add_entity

pytestmark = pytest.mark.integration


@pytest.fixture
def governed(db_session: Session, owner_engine, pair: Pair) -> Pair:
    """The pair world with an enabled grant rule that reads through the link type."""

    db_session.commit()
    govern_links_by_grant(owner_engine, pair.project)
    return pair


@contextlib.contextmanager
def _signed_in(w: Pair, person: uuid.UUID) -> Iterator[None]:
    """What the API middleware establishes for an authenticated person's request."""

    with request_principal_scope(), tenant_scope(w.project.tenant_id):
        set_request_principal("user", str(person))
        yield


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "headers": [], "client": None})


def _retract(session: Session, w: Pair, monkeypatch: pytest.MonkeyPatch, person: uuid.UUID):
    monkeypatch.setattr(retraction_route, "get_session", lambda: contextlib.nullcontext(session))
    with _signed_in(w, person):
        return retraction_route.retract_ambiguous_cross_project_links(
            retraction_route.AmbiguousLinkRetractionBody(
                project_id=w.project.id,
                target_project_id=w.hub.id,
                link_relationship_type=LINK,
                dry_run=False,
            ),
            _request(),
            user=_auth(person, admin=person == w.project.owner_id),
            branch_id=None,
        )


def _delete(
    session: Session,
    w: Pair,
    monkeypatch: pytest.MonkeyPatch,
    person: uuid.UUID,
    relationship_id: uuid.UUID,
) -> None:
    monkeypatch.setattr(delete_route, "get_session", lambda: contextlib.nullcontext(session))
    with _signed_in(w, person):
        delete_route.delete_relationship(
            relationship_id,
            _request(),
            project_id=w.project.id,
            user=_auth(person, admin=person == w.project.owner_id),
        )


def _new_link(session: Session, w: Pair, source_name: str) -> uuid.UUID:
    link = link_type(
        session,
        source_project_id=w.project.id,
        target_project_id=w.hub.id,
        relationship_type=LINK,
        entity_type_name="person",
    )
    relationship = create_link(
        session,
        tenant_id=w.project.tenant_id,
        project_id=w.project.id,
        source_entity_id=w.io[source_name].id,
        target_entity_id=w.roster[source_name].id,
        link=link,
        actor_id=w.project.owner_id,
        metadata={},
    )
    session.commit()
    return relationship.id


def _without_grant_authority(session: Session, w: Pair) -> uuid.UUID:
    """A project editor who may configure resolution but holds no grant authority."""

    return _member(session, (w.project, _SOURCE_CAPS), (w.hub, ["ontology.data.read"]))


def _assert_refused_by_the_input_guard(raised: pytest.ExceptionInfo[Exception]) -> None:
    """The database input guard refused, whatever wrapped its error on the way out.

    On Main the guarded delete first reaches Postgres in the audit write's
    autoflush, which reports a required audit write that could not happen.
    """

    error: BaseException | None = raised.value
    while error is not None and not isinstance(error, DBAPIError):
        error = error.__cause__ or error.__context__
    assert isinstance(error, DBAPIError), raised.value
    assert error.orig.pgcode == "42501"
    assert "protected" in str(error.orig)


def _link_exists(session: Session, relationship_id: uuid.UUID) -> bool:
    """Whether the link is visible in the ambient branch scope."""

    return (
        session.exec(
            select(EntityRelationship).where(col(EntityRelationship.id) == relationship_id)
        ).first()
        is not None
    )


def _branch_changes(session: Session, branch_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = session.exec(
        select(ProjectBranchChange)
        .where(col(ProjectBranchChange.branch_id) == branch_id)
        .where(col(ProjectBranchChange.resource_kind) == "relationship")
        .execution_options(include_all_project_branches=True)
    ).all()
    return {row.logical_resource_id: row.change_type for row in rows}


def _branch_with_ambiguous_link(session: Session, w: Pair, session_factory):
    """Main holds the run's unique links; the branch adds a second Cara Diaz link."""

    main_run = _execute(session, _run(session, w), session_factory)
    assert main_run.counts["links_created"] == 2, main_run.error_text
    main_links = set(_links(session))
    branch = new_branch(session, w.project)
    other_cara = add_entity(session, w.hub, "Cara Diaz", "person")
    session.commit()
    with selected_branch_scope(branch.id):
        queued = _execute(session, _run(session, w, apply=False), session_factory)
        _legacy_link(session, w, w.io["Cara Diaz"], other_cara, queued.id)
        assert (w.io["Cara Diaz"].id, other_cara.id) in _links(session)
    return branch, main_links, other_cara


def test_retraction_in_a_branch_of_a_governed_project_succeeds_for_the_grant_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch, session_factory
) -> None:
    w = governed
    branch, main_links, other_cara = _branch_with_ambiguous_link(db_session, w, session_factory)

    with selected_branch_scope(branch.id):
        applied = _retract(db_session, w, monkeypatch, w.project.owner_id)

        assert applied.project_branch_id == branch.id
        assert [(r.source_entity_id, r.target_entity_id) for r in applied.retractions] == [
            (w.io["Cara Diaz"].id, other_cara.id)
        ]
        db_session.expire_all()
        assert set(_links(db_session)) == main_links
    assert set(_links(db_session)) == main_links
    retracted = applied.retractions[0].relationship_ids[0]
    assert _branch_changes(db_session, branch.id)[retracted] == "deleted"


def test_retraction_in_a_branch_of_a_governed_project_refuses_a_person_without_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch, session_factory
) -> None:
    w = governed
    branch, main_links, other_cara = _branch_with_ambiguous_link(db_session, w, session_factory)
    editor = _without_grant_authority(db_session, w)

    with selected_branch_scope(branch.id):
        with pytest.raises(DBAPIError) as refused:
            _retract(db_session, w, monkeypatch, editor)
        db_session.rollback()

        _assert_refused_by_the_input_guard(refused)
        assert (w.io["Cara Diaz"].id, other_cara.id) in _links(db_session)
    assert set(_links(db_session)) == main_links


@pytest.mark.parametrize("owner", ["main", "branch"])
def test_relationship_delete_in_a_branch_of_a_governed_project_succeeds_for_the_grant_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch, owner: str
) -> None:
    w = governed
    main_link = _new_link(db_session, w, "Ana Ruiz")
    branch = new_branch(db_session, w.project)
    with selected_branch_scope(branch.id):
        target = main_link if owner == "main" else _new_link(db_session, w, "Cara Diaz")

        _delete(db_session, w, monkeypatch, w.project.owner_id, target)

        db_session.expire_all()
        assert not _link_exists(db_session, target)
    assert _branch_changes(db_session, branch.id)[target] == "deleted"
    main_rows = {
        row.id
        for row in db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.relationship_type) == LINK)
        ).all()
    }
    assert main_rows == {main_link}


@pytest.mark.parametrize("owner", ["main", "branch"])
def test_relationship_delete_in_a_branch_of_a_governed_project_refuses_without_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch, owner: str
) -> None:
    w = governed
    main_link = _new_link(db_session, w, "Ana Ruiz")
    editor = _without_grant_authority(db_session, w)
    branch = new_branch(db_session, w.project)
    with selected_branch_scope(branch.id):
        target = main_link if owner == "main" else _new_link(db_session, w, "Cara Diaz")

        with pytest.raises(DBAPIError) as refused:
            _delete(db_session, w, monkeypatch, editor, target)
        db_session.rollback()

        _assert_refused_by_the_input_guard(refused)
        assert _link_exists(db_session, target)
    assert _branch_changes(db_session, branch.id).get(target) != "deleted"


def test_relationship_delete_on_main_of_a_governed_project_follows_grant_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = governed
    refused_link = _new_link(db_session, w, "Ana Ruiz")
    editor = _without_grant_authority(db_session, w)

    with pytest.raises(Exception) as refused:
        _delete(db_session, w, monkeypatch, editor, refused_link)
    db_session.rollback()
    _delete(db_session, w, monkeypatch, w.project.owner_id, refused_link)

    _assert_refused_by_the_input_guard(refused)
    db_session.expire_all()
    assert db_session.get(EntityRelationship, refused_link) is None


@pytest.mark.parametrize("authorized", [True, False])
def test_discarding_a_branch_tombstone_of_a_governed_link_follows_grant_authority(
    db_session: Session, governed: Pair, monkeypatch: pytest.MonkeyPatch, authorized: bool
) -> None:
    from backend.modules.project_branches.discard import discard_uncommitted_graph_changes

    w = governed
    main_link = _new_link(db_session, w, "Ana Ruiz")
    editor = _without_grant_authority(db_session, w)
    person = w.project.owner_id if authorized else editor
    branch = new_branch(db_session, w.project)
    with selected_branch_scope(branch.id):
        _delete(db_session, w, monkeypatch, w.project.owner_id, main_link)
        tombstone = db_session.exec(
            select(ProjectBranchChange)
            .where(col(ProjectBranchChange.branch_id) == branch.id)
            .where(col(ProjectBranchChange.logical_resource_id) == main_link)
            .execution_options(include_all_project_branches=True)
        ).one()

        with _signed_in(w, person):
            if authorized:
                discard_uncommitted_graph_changes(
                    db_session, branch=branch, changes=[tombstone], actor_id=person
                )
                db_session.commit()
            else:
                with pytest.raises(DBAPIError) as refused:
                    discard_uncommitted_graph_changes(
                        db_session, branch=branch, changes=[tombstone], actor_id=person
                    )
                db_session.rollback()
                _assert_refused_by_the_input_guard(refused)

        db_session.expire_all()
        assert _link_exists(db_session, main_link) == authorized
    assert (main_link in _branch_changes(db_session, branch.id)) != authorized
