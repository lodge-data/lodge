"""Activation re-points members of a merged canonical to the end of the chain."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphEffectiveMembership,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.tests.unit.access.test_revision_effective_membership_store import (
    _entities,
    _member,
    _revision,
)

pytestmark = pytest.mark.unit


def _effective(db_session: Session, revision_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
    rows = db_session.exec(
        select(EntityGraphEffectiveMembership).where(
            EntityGraphEffectiveMembership.revision_id == revision_id
        )
    ).all()
    return {
        row.member_entity_id: row.canonical_entity_id
        for row in rows
        if row.member_entity_id != row.canonical_entity_id
    }


def _chain(db_session: Session, project: Project):
    """A chain: a -> b recorded first, then b merged into c."""
    a, b, c = _entities(db_session, project, 3)
    root = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    _member(db_session, project, root, canonical=b, member=a)
    project.active_entity_graph_revision_id = root.id
    db_session.add(project)
    head = _revision(db_session, project, 2, GRAPH_REVISION_INACTIVE, parent=root.id)
    _member(db_session, project, head, canonical=c, member=b)
    db_session.commit()
    return a, b, c, head


def test_activation_maps_a_member_of_a_merged_canonical_to_the_live_canonical(
    db_session: Session, project: Project
) -> None:
    a, b, c, head = _chain(db_session, project)

    activated = ir.activate_entity_graph_revision(
        db_session, revision_id=head.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    assert activated.metadata_json["closed_merge_chains"] == 1
    assert _effective(db_session, head.id) == {a.id: c.id, b.id: c.id}
    delta = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            EntityGraphRevisionMembership.revision_id == head.id,
            EntityGraphRevisionMembership.member_entity_id == a.id,
        )
    ).one()
    assert delta.canonical_entity_id == c.id


def test_the_live_canonical_reads_the_sources_of_the_re_pointed_member(
    db_session: Session, project: Project
) -> None:
    a, b, c, head = _chain(db_session, project)
    ir.activate_entity_graph_revision(db_session, revision_id=head.id, tenant_id=project.tenant_id)
    db_session.commit()

    owners = source_owners(
        db_session, entity_ids=[c.id], tenant_id=project.tenant_id, project_id=project.id
    )

    assert c.id in owners.get(a.id, set())
    assert c.id in owners.get(b.id, set())


def test_a_flat_revision_writes_nothing(db_session: Session, project: Project) -> None:
    a, b, c = _entities(db_session, project, 3)
    head = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, head, canonical=c, member=a)
    _member(db_session, project, head, canonical=c, member=b)
    db_session.commit()

    activated = ir.activate_entity_graph_revision(
        db_session, revision_id=head.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    assert activated.metadata_json["closed_merge_chains"] == 0
    assert _effective(db_session, head.id) == {a.id: c.id, b.id: c.id}


def test_forced_reactivation_repairs_an_already_active_chained_revision(
    db_session: Session, project: Project
) -> None:
    """The production repair: re-activating the active revision closes its chains."""
    a, b, c = _entities(db_session, project, 3)
    root = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, root, canonical=b, member=a)
    head = _revision(db_session, project, 2, GRAPH_REVISION_ACTIVE, parent=root.id)
    _member(db_session, project, head, canonical=c, member=b)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.commit()

    ir.activate_entity_graph_revision(
        db_session, revision_id=head.id, tenant_id=project.tenant_id, force=True
    )
    db_session.commit()

    assert _effective(db_session, head.id) == {a.id: c.id, b.id: c.id}


def test_a_three_hop_chain_ends_at_the_live_canonical(
    db_session: Session, project: Project
) -> None:
    a, b, c, d = _entities(db_session, project, 4)
    first = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, first, canonical=b, member=a)
    second = _revision(db_session, project, 2, GRAPH_REVISION_INACTIVE, parent=first.id)
    _member(db_session, project, second, canonical=c, member=b)
    head = _revision(db_session, project, 3, GRAPH_REVISION_INACTIVE, parent=second.id)
    _member(db_session, project, head, canonical=d, member=c)
    db_session.commit()

    activated = ir.activate_entity_graph_revision(
        db_session, revision_id=head.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    assert activated.metadata_json["closed_merge_chains"] == 2
    assert _effective(db_session, head.id) == {a.id: d.id, b.id: d.id, c.id: d.id}


def test_a_merge_cycle_fails_closure_instead_of_leaving_a_stale_pointer(
    db_session: Session, project: Project
) -> None:
    a, b = _entities(db_session, project, 2)
    head = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, head, canonical=b, member=a)
    _member(db_session, project, head, canonical=a, member=b)
    db_session.commit()

    from backend.modules.ontology.identity_resolution.revisions.revision_chain_closure import (
        close_revision_merge_chains,
    )
    from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

    with pytest.raises(IdentityResolutionError, match="merge cycle"):
        close_revision_merge_chains(db_session, revision=head)
