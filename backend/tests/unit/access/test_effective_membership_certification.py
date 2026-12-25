"""Active revisions always reach a persisted effective set, never per read.

A baseline revision is created active and never passes through activation, so
it used to keep no completion certificate and every read of it rebuilt the
effective set inside the read statement. Baselines now certify at creation, reads request a
worker job once when they meet an uncertified active revision, and a scheduled sweep backfills
the rest.
"""

from __future__ import annotations

import uuid
from typing import Any

import fakeredis
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
    set_active_entity_graph_revision_pointer,
    uncertified_active_revisions,
)
from backend.modules.ontology.identity_resolution.revisions import revision_effective_certify
from backend.modules.ontology.identity_resolution.revisions.revision_effective_certify import (
    certify_active_revision,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    effective_memberships_certified,
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
    ensure_baseline_entity_graph_revision,
)
from backend.workers import effective_memberships

pytestmark = pytest.mark.unit


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch, redis_client: fakeredis.FakeRedis) -> list[str]:
    """Capture certification jobs instead of sending them; fresh process memo."""

    messages: list[str] = []

    def capture(*, kwargs: dict[str, Any], **_options: Any) -> None:
        messages.append(kwargs["revision_id"])

    monkeypatch.setattr(
        effective_memberships.certify_effective_memberships_actor, "send_with_options", capture
    )
    monkeypatch.setattr(revision_effective_certify, "_requested_at", {})
    return messages


def _uncertified_baseline(db_session: Session, project: Project) -> EntityGraphRevision:
    """A baseline as production holds them: active, no completion certificate."""

    revision = ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    invalidate_effective_memberships(db_session, revision_ids=[revision.id])
    db_session.commit()
    return revision


def _uncertified_ids(db_session: Session) -> set[uuid.UUID]:
    return {r.revision_id for r in uncertified_active_revisions(db_session, limit=50)}


def test_baseline_revision_is_certified_at_creation(db_session: Session, project: Project) -> None:
    revision = ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()

    assert effective_memberships_certified(db_session, revision_id=revision.id)
    count = db_session.execute(
        text(
            "SELECT membership_count FROM entity_graph_effective_membership_completions "
            "WHERE revision_id = :id"
        ),
        {"id": revision.id},
    ).scalar_one()
    assert count == 0


def test_certify_persists_an_uncertified_active_revision_once(
    db_session: Session, project: Project
) -> None:
    revision = _uncertified_baseline(db_session, project)
    assert revision.id in _uncertified_ids(db_session)

    assert certify_active_revision(db_session, revision_id=revision.id) == 0
    db_session.commit()

    assert effective_memberships_certified(db_session, revision_id=revision.id)
    assert revision.id not in _uncertified_ids(db_session)
    # Already certified: a duplicate delivery is a no-op.
    assert certify_active_revision(db_session, revision_id=revision.id) is None


def test_certify_skips_a_revision_that_is_no_longer_active(
    db_session: Session, project: Project
) -> None:
    revision = _uncertified_baseline(db_session, project)
    revision.status = GRAPH_REVISION_INACTIVE
    db_session.add(revision)
    db_session.commit()

    assert certify_active_revision(db_session, revision_id=revision.id) is None
    assert certify_active_revision(db_session, revision_id=uuid.uuid4()) is None
    assert not effective_memberships_certified(db_session, revision_id=revision.id)


def test_certify_reaches_a_branch_owned_revision(db_session: Session, project: Project) -> None:
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="draft", clock_at=utcnow()
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        revision = EntityGraphRevision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            revision_number=2,
            status=GRAPH_REVISION_ACTIVE,
            label="branch revision",
            source_kind="baseline",
            activated_at=utcnow(),
        )
        db_session.add(revision)
        db_session.flush()
        set_active_entity_graph_revision_pointer(db_session, revision=revision)
        revision_id = revision.id
        db_session.commit()
    assert revision_id in _uncertified_ids(db_session)

    # From Main, as the worker runs: Main cannot see the branch's row itself.
    assert certify_active_revision(db_session, revision_id=revision_id) == 0
    db_session.commit()
    assert effective_memberships_certified(db_session, revision_id=revision_id)


def test_reads_of_an_uncertified_revision_request_one_job(
    db_session: Session, project: Project, sent: list[str]
) -> None:
    revision = _uncertified_baseline(db_session, project)

    for _ in range(5):
        assert active_entity_graph_revision_id(db_session, project_id=project.id) == revision.id

    assert sent == [str(revision.id)]


def test_another_process_does_not_request_while_one_is_pending(
    db_session: Session,
    project: Project,
    sent: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _uncertified_baseline(db_session, project)
    active_entity_graph_revision_id(db_session, project_id=project.id)
    # A second process: its own empty memo, the shared Redis key still held.
    monkeypatch.setattr(revision_effective_certify, "_requested_at", {})
    active_entity_graph_revision_id(db_session, project_id=project.id)

    assert sent == [str(revision.id)]


def test_reads_of_a_certified_revision_request_nothing(
    db_session: Session, project: Project, sent: list[str]
) -> None:
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()

    assert active_entity_graph_revision_id(db_session, project_id=project.id) is not None
    assert sent == []


def test_worker_job_certifies_and_releases_the_request(
    db_session: Session,
    project: Project,
    sent: list[str],
    redis_client: fakeredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = _uncertified_baseline(db_session, project)
    active_entity_graph_revision_id(db_session, project_id=project.id)
    assert redis_client.keys("lodge:effective-membership-certify:*")

    class _Session:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, *_exc: object) -> None:
            return None

    import backend.workers.runtime as runtime

    monkeypatch.setattr(runtime, "get_session", _Session)
    effective_memberships.certify_effective_memberships_actor.fn(str(revision.id))

    assert effective_memberships_certified(db_session, revision_id=revision.id)
    assert not redis_client.keys("lodge:effective-membership-certify:*")
