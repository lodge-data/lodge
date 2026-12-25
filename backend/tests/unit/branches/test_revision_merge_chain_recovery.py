"""Chain repair closes what it can and fails activation for a cycle or an over-deep chain."""

from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import GRAPH_REVISION_INACTIVE
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions import revisions_lifecycle_ops
from backend.modules.ontology.identity_resolution.revisions.revision_chain_closure import (
    close_revision_merge_chains,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.tests.unit.access.test_revision_effective_membership_store import (
    _entities,
    _member,
    _revision,
    _walk,
)
from backend.tests.unit.branches.test_revision_merge_chain_closure import _chain, _effective

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("cycle_size", [2, 3, 4, 5])
def test_a_cycle_fails_activation_and_leaves_the_revision_untouched(
    db_session: Session, project: Project, cycle_size: int
) -> None:
    cycle = _entities(db_session, project, cycle_size)
    incoming, a, b, terminal = _entities(db_session, project, 4)
    revision = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    edges = [(member, cycle[(index + 1) % cycle_size]) for index, member in enumerate(cycle)]
    edges.extend([(incoming, cycle[0]), (a, b), (b, terminal)])
    for member, canonical in edges:
        _member(db_session, project, revision, canonical=canonical, member=member)
    db_session.commit()
    expected = {(member.id, canonical.id) for member, canonical in edges}
    revision_id, tenant_id = revision.id, project.tenant_id

    with pytest.raises(IdentityResolutionError, match="cannot be resolved"):
        ir.activate_entity_graph_revision(db_session, revision_id=revision_id, tenant_id=tenant_id)
    db_session.rollback()

    # The failed activation rolled back, including the repair of a -> b -> terminal.
    assert _walk(db_session, revision_id) == expected
    db_session.refresh(revision)
    assert revision.status == GRAPH_REVISION_INACTIVE


def test_a_chain_past_the_hop_cap_fails_activation_naming_the_stranded_members(
    db_session: Session, project: Project
) -> None:
    entities = _entities(db_session, project, 66)
    revision = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    for member, canonical in zip(entities, entities[1:]):
        _member(db_session, project, revision, canonical=canonical, member=member)
    db_session.commit()

    # The first member cannot reach the terminal within the 64-hop bound, so
    # closure refuses rather than record an intermediate as terminal.
    with pytest.raises(IdentityResolutionError, match="deeper than 64 hops") as raised:
        close_revision_merge_chains(db_session, revision=revision)
    assert str(entities[0].id) in str(raised.value)
    db_session.rollback()
    assert _walk(db_session, revision.id) == {
        (member.id, canonical.id) for member, canonical in zip(entities, entities[1:])
    }


def test_activation_failure_rolls_back_chain_repair_and_retry_closes_it_once(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, terminal, revision = _chain(db_session, project)
    revision_id = revision.id
    previous_active = project.active_entity_graph_revision_id
    tenant_id = project.tenant_id
    original = {(a.id, b.id), (b.id, terminal.id)}
    expected = {a.id: terminal.id, b.id: terminal.id}

    def interrupt_read_model(*args, **kwargs):
        raise RuntimeError("worker interrupted before activation commit")

    with monkeypatch.context() as patch:
        patch.setattr(revisions_lifecycle_ops, "apply_read_model", interrupt_read_model)
        with pytest.raises(RuntimeError, match="worker interrupted"):
            ir.activate_entity_graph_revision(
                db_session, revision_id=revision_id, tenant_id=tenant_id
            )
    db_session.rollback()
    db_session.refresh(project)
    assert project.active_entity_graph_revision_id == previous_active
    assert _walk(db_session, revision_id) == original

    ir.activate_entity_graph_revision(db_session, revision_id=revision_id, tenant_id=tenant_id)
    db_session.commit()
    assert _effective(db_session, revision_id) == expected
    # Repeating the operator repair must not change the result or claim more repairs.
    activated = ir.activate_entity_graph_revision(
        db_session, revision_id=revision_id, tenant_id=tenant_id, force=True
    )
    db_session.commit()
    assert activated.metadata_json["closed_merge_chains"] == 0
    assert _effective(db_session, revision_id) == expected
