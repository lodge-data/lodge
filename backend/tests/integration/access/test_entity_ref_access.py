"""A redirect or tombstone is served only to a caller who could read the entity (M1, M2, L1)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology.entity_ref_reads import answer_refs
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entity_tombstones import EntityTombstone
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.asset_sharing_api import member
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = pytest.mark.integration


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        yield


def _status(db_session: Session, project: Project, entity_id: uuid.UUID) -> str:
    (answer,) = answer_refs(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity_id],
        listed=False,
    )
    return answer.status


def _delete_as_owner(db_session: Session, *entity_ids: uuid.UUID) -> None:
    with owner_role(db_session):
        tombstone_entities(db_session, entity_ids, reason=TombstoneReason.BRANCH_PURGED)
        db_session.execute(
            text("DELETE FROM entities WHERE id = ANY(:ids)"), {"ids": list(entity_ids)}
        )
    db_session.commit()


def _setup(db_session: Session, project: Project, user: User) -> AthleteKeys:
    member(db_session, project, user)
    return define_dimension(db_session, project, "clearance", ["secret", "public"])


def test_a_redirect_needs_the_members_own_whole_record_operations(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """Public readers cannot learn the survivor of a member that withholds `embed`."""

    survivor, member_row, other = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, member_row, other)
    survivor_id, member_id, other_id = survivor.id, member_row.id, other.id
    defined = _setup(db_session, project, normal_user)
    restrict_operation(db_session, defined, "entity", member_id, "embed", "public")

    with _as(project, normal_user):
        assert _status(db_session, project, member_id) == "redirect"
        assert _status(db_session, project, other_id) == "redirect"
        with public_disclosure():
            assert _status(db_session, project, member_id) == "not_found"
            assert _status(db_session, project, other_id) == "redirect"
        assert _status(db_session, project, survivor_id) == "live"


def test_a_redirect_needs_the_member_to_be_readable_by_record(
    db_session: Session, project: Project, normal_user: User
) -> None:
    survivor, member_row = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member_row)
    member_id = member_row.id
    defined = _setup(db_session, project, normal_user)
    restrict_entity(db_session, defined, member_id, "secret")
    db_session.commit()

    with _as(project, normal_user):
        assert _status(db_session, project, member_id) == "not_found"
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "secret")
    db_session.commit()
    with _as(project, normal_user):
        assert _status(db_session, project, member_id) == "redirect"


def test_a_tombstone_snapshots_the_record_requirement_it_is_served_under(
    db_session: Session, project: Project, normal_user: User
) -> None:
    gone, open_gone = make_entities(db_session, project, 2)
    gone_id, open_id = gone.id, open_gone.id
    defined = _setup(db_session, project, normal_user)
    restrict_entity(db_session, defined, gone_id, "secret")
    db_session.commit()
    _delete_as_owner(db_session, gone_id, open_id)

    with owner_role(db_session):
        row = db_session.get(EntityTombstone, gone_id)
        assert row is not None and row.access_tuple_id is not None
        open_row = db_session.get(EntityTombstone, open_id)
        assert open_row is not None and open_row.access_tuple_id is None

    with _as(project, normal_user):
        assert _status(db_session, project, gone_id) == "not_found"
        assert _status(db_session, project, open_id) == "tombstone"
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "secret")
    db_session.commit()
    with _as(project, normal_user):
        assert _status(db_session, project, gone_id) == "tombstone"


def test_a_tombstone_honours_the_embed_restriction_for_public_readers(
    db_session: Session, project: Project, normal_user: User
) -> None:
    gone, open_gone = make_entities(db_session, project, 2)
    gone_id, open_id = gone.id, open_gone.id
    defined = _setup(db_session, project, normal_user)
    restrict_operation(db_session, defined, "entity", gone_id, "embed", "public")
    _delete_as_owner(db_session, gone_id, open_id)

    with _as(project, normal_user):
        assert _status(db_session, project, gone_id) == "tombstone"
        with public_disclosure():
            assert _status(db_session, project, gone_id) == "not_found"
            assert _status(db_session, project, open_id) == "tombstone"


def test_a_branchs_tombstone_is_served_only_while_that_branch_is_selected(
    db_session: Session, project: Project, normal_user: User
) -> None:
    (gone,) = make_entities(db_session, project, 1)
    gone_id = gone.id
    member(db_session, project, normal_user)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"tombstones-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    _delete_as_owner(db_session, gone_id)
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE entity_tombstones SET owning_branch_id = :b WHERE entity_id = :e"),
            {"b": branch_id, "e": gone_id},
        )
    db_session.commit()

    with _as(project, normal_user):
        assert _status(db_session, project, gone_id) == "not_found"
        with selected_branch_scope(branch_id):
            assert _status(db_session, project, gone_id) == "tombstone"
