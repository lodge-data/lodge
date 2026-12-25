"""Set-based supersede of stale proposed decisions.

The sweep runs as a throttled background task on review-queue page loads;
it must be one UPDATE, and it
must match the per-row loop it replaced: an endpoint is inactive when the
sweeping session sees its entity row archived, ``retired_entity_id`` records the
first inactive endpoint (source before candidate), and live pairs are untouched.
A row the session cannot see stays open: the endpoint foreign keys are ON DELETE
SET NULL, so an unseen row is hidden from the reader, not retired.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.decisions import (
    supersede_stale_open_decisions,
)

pytestmark = pytest.mark.unit


def _entity(project: Project, name: str, *, archived: bool = False) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        archived_at=utcnow() if archived else None,
    )


def _decision(
    project: Project,
    source: Entity,
    candidate: Entity,
) -> EntityResolutionDecision:
    sid, cid = source.id, candidate.id
    first, second = sorted([str(sid), str(cid)])
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{first}:{second}",
        source_entity_id=sid,
        candidate_entity_id=cid,
        status=RESOLUTION_DECISION_PROPOSED,
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        source_entity_snapshot={},
        candidate_entity_snapshot={},
    )


def test_supersedes_archived_and_missing_endpoints_only(
    db_session: Session, project: Project
) -> None:
    live_a = _entity(project, "Live A")
    live_b = _entity(project, "Live B")
    live_c = _entity(project, "Live C")
    archived = _entity(project, "Archived", archived=True)
    archived_src = _entity(project, "Archived Src", archived=True)
    db_session.add_all([live_a, live_b, live_c, archived, archived_src])
    db_session.flush()

    live_pair = _decision(project, live_a, live_b)
    archived_candidate = _decision(project, live_c, archived)
    # both endpoints inactive: source must win retired_entity_id precedence
    both_inactive = _decision(project, archived_src, archived)
    db_session.add_all([live_pair, archived_candidate, both_inactive])
    db_session.commit()

    superseded = supersede_stale_open_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()
    for row in (live_pair, archived_candidate, both_inactive):
        db_session.refresh(row)

    assert superseded == 2
    assert live_pair.status == RESOLUTION_DECISION_PROPOSED
    assert archived_candidate.status == RESOLUTION_DECISION_SUPERSEDED
    # candidate is the inactive endpoint here
    assert archived_candidate.retired_entity_id == archived.id
    assert both_inactive.status == RESOLUTION_DECISION_SUPERSEDED
    # source inactive takes precedence, matching the replaced loop
    assert both_inactive.retired_entity_id == archived_src.id
    assert archived_candidate.decided_at is not None
    assert (
        archived_candidate.decision_note
        == "superseded because a resolution endpoint is no longer active"
    )


def test_second_sweep_is_a_no_op(db_session: Session, project: Project) -> None:
    live = _entity(project, "Live")
    archived = _entity(project, "Gone", archived=True)
    db_session.add_all([live, archived])
    db_session.flush()
    db_session.add(_decision(project, live, archived))
    db_session.commit()

    first = supersede_stale_open_decisions(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    second = supersede_stale_open_decisions(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert first == 1
    assert second == 0


def test_inactivation_hook_supersedes_and_records_dead_endpoint(
    db_session: Session, project: Project
) -> None:
    """Write sites that archive entities call the hook; it closes open pairs
    touching those entities and records which endpoint died (source wins)."""
    from backend.modules.ontology.resolution.helpers import (
        supersede_open_decisions_for_inactivated_entities,
    )

    doomed = _entity(project, "Doomed")
    doomed_b = _entity(project, "Doomed B")
    live = _entity(project, "Live")
    other = _entity(project, "Other")
    db_session.add_all([doomed, doomed_b, live, other])
    db_session.flush()

    touched = _decision(project, doomed, live)
    both_dead = _decision(project, doomed, doomed_b)
    untouched = _decision(project, live, other)
    db_session.add_all([touched, both_dead, untouched])
    db_session.commit()

    count = supersede_open_decisions_for_inactivated_entities(
        db_session,
        entity_ids=[doomed.id, doomed_b.id],
        note="superseded because the entity was removed by materialization cleanup",
    )
    db_session.commit()
    for row in (touched, both_dead, untouched):
        db_session.refresh(row)

    assert count == 2
    assert touched.status == RESOLUTION_DECISION_SUPERSEDED
    assert touched.retired_entity_id == doomed.id
    assert both_dead.status == RESOLUTION_DECISION_SUPERSEDED
    assert both_dead.retired_entity_id == doomed.id
    assert untouched.status == RESOLUTION_DECISION_PROPOSED
    assert (
        touched.decision_note
        == "superseded because the entity was removed by materialization cleanup"
    )


def test_inactivation_hook_empty_input_is_noop(db_session: Session) -> None:
    from backend.modules.ontology.resolution.helpers import (
        supersede_open_decisions_for_inactivated_entities,
    )

    assert (
        supersede_open_decisions_for_inactivated_entities(db_session, entity_ids=[], note="n/a")
        == 0
    )
