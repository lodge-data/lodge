"""A project reset keeps every person's merge and cannot-link (guarantee G4).

Discarding them is a separate decision: the operator states how many there
are, and a stale count resets nothing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution.runs.reset as reset_module
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    AUTO_APPLIED_DISPOSITION,
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.reset_human_decisions import (
    HumanDecisionCountMismatch,
)
from backend.modules.ontology.resolution.helpers import entity_snapshot
from backend.tests.integration.ontology.test_resolution_decision_durability import (
    _cannot_link,
    _entity,
    _row,
)

pytestmark = pytest.mark.integration


def _reset(session: Session, project: Project, **kwargs) -> dict:
    return reset_module.reset_project_resolution_state(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
        preserve_run_id=uuid.uuid4(),
        **kwargs,
    )


def _reset_world(
    session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """A person's cannot-link, a person's physical merge, a model's rejection, and
    the merge's keeper, by id (the reset deletes rows a loaded instance names)."""

    monkeypatch.setattr(reset_module, "activate_entity_graph_revision", lambda *_a, **_k: None)
    monkeypatch.setattr(reset_module, "_compact_reset_tables", lambda _session, **_k: None)
    session.add(
        EntityGraphRevision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_number=1,
            status=GRAPH_REVISION_ACTIVE,
            source_kind="baseline",
        )
    )
    first = _entity(session, project, "Iris Novak")
    second = _entity(session, project, "I. Novak")
    keeper = _entity(session, project, "Theo Grant")
    retired = _entity(session, project, "T. Grant")
    stranger = _entity(session, project, "Theo Granger")
    cannot_link = _cannot_link(session, project, first, second)
    merge = _row(
        project,
        retired,
        keeper,
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        disposition="manual",
    )
    automated = _row(
        project,
        keeper,
        stranger,
        status=RESOLUTION_DECISION_REJECTED,
        protected=False,
        disposition=AUTO_APPLIED_DISPOSITION,
    )
    session.add_all([merge, automated])
    session.flush()
    keeper_before = entity_snapshot(keeper)
    session.add(
        EntityMergeHistory(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            decision_id=merge.id,
            keeper_entity_id=keeper.id,
            retired_entity_id=retired.id,
            keeper_entity_snapshot_before=keeper_before,
            retired_entity_snapshot_before=entity_snapshot(retired),
            keeper_entity_snapshot_after={**keeper_before, "canonical_name": "Theo Grant merged"},
            merged_at=datetime.now(UTC),
        )
    )
    keeper.canonical_name = "Theo Grant merged"
    session.add(keeper)
    session.delete(retired)
    session.commit()
    return cannot_link.id, merge.id, automated.id, keeper.id


def test_a_reset_keeps_every_person_decision_unless_their_count_is_confirmed(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    cannot_link, merge, automated, keeper = _reset_world(db_session, project, monkeypatch)

    counts = _reset(db_session, project)

    assert counts["human_decisions_kept"] == 2
    assert counts["human_decisions_discarded"] == 0
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, cannot_link).status == "rejected"
    assert db_session.get(EntityResolutionDecision, merge).status == "accepted"
    assert db_session.get(EntityResolutionDecision, automated) is None
    # The person's physical merge stands: its keeper is not restored.
    assert db_session.get(Entity, keeper).canonical_name == "Theo Grant merged"
    assert counts["physical_merges_restored"] == 0


def test_a_reset_with_a_stale_count_changes_nothing(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    cannot_link, merge, automated, _keeper = _reset_world(db_session, project, monkeypatch)

    with pytest.raises(HumanDecisionCountMismatch) as raised:
        _reset(db_session, project, discard_human_decisions=1)

    assert (raised.value.confirmed, raised.value.current) == (1, 2)
    db_session.rollback()
    for decision_id in (cannot_link, merge, automated):
        assert db_session.get(EntityResolutionDecision, decision_id) is not None


def test_a_reset_discards_person_decisions_only_with_their_exact_count(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    cannot_link, merge, _automated, keeper = _reset_world(db_session, project, monkeypatch)

    counts = _reset(db_session, project, discard_human_decisions=2)

    assert counts["human_decisions_discarded"] == 2
    assert counts["physical_merges_restored"] == 1
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, cannot_link) is None
    assert db_session.get(EntityResolutionDecision, merge) is None
    assert db_session.get(Entity, keeper).canonical_name == "Theo Grant"
