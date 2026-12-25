"""Real merges preserve decisions and later lineage without inventing an actor."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.marking_lineage import copy_marking_sources
from backend.tests.integration.access.test_canonical_marking_propagation import _edge
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings


@pytest.mark.parametrize("on_branch", [False, True])
def test_actual_merge_keeps_original_decision_and_propagates_later_keeper_children(
    engine, owner_engine, access_fixture, monkeypatch, on_branch
):
    f = access_fixture
    victim = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    monkeypatch.setattr(
        "backend.modules.ontology.entity_profiles.service._llm_generated_summary",
        lambda *args, **kwargs: None,
    )
    with Session(owner_engine) as session:
        branch = (
            ProjectBranch(
                tenant_id=f.tenant, project_id=f.project, name="Merge review", created_by=actor
            )
            if on_branch
            else None
        )
        if branch is not None:
            session.add(branch)
            session.flush()
        branch_id = branch.id if branch is not None else None
        records = [
            Entity(tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=n)
            for n in ("Surviving record", "Later child")
        ]
        session.add_all(records)
        session.flush()
        keeper, child = [e.id for e in records]
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=victim,
            operations=["agent"],
        )
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session, selected_branch_scope(branch_id):
        merged = merge_entity_batch(
            session,
            project_id=f.project,
            tenant_id=f.tenant,
            keeper_entity_id=keeper,
            duplicate_entity_ids=[victim],
            actor_id=actor,
            canonical_name=None,
            note="same record",
        ).keeper
        assert (merged.id == keeper) is (not on_branch)
        session.commit()
        settle_markings(owner_engine)
    # The duplicate stays (archived on Main, hidden by membership on a branch)
    # and keeps its own marking, while its survivor carries a copy.
    with _as(engine, f) as session:
        assert session.get(Entity, victim) is not None
        assert set(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',CAST(:ids AS uuid[]),'agent')"
                ),
                {"p": f.project, "ids": [keeper, victim]},
            )
        ) == {keeper, victim}
    with Session(owner_engine) as session:
        copied = session.execute(
            text(
                "SELECT a.id,a.assigned_by,p.origin,t.source_id "
                "FROM lodge_private.steward_markings a "
                "JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id "
                "JOIN lodge_private.marking_source_transfers t ON t.copied_source_id=a.id "
                "WHERE a.target_id=:keeper"
            ),
            {"keeper": keeper},
        ).one_or_none()
        assert copied is not None
        assert copied.assigned_by == actor and copied.origin == "manual"
        assert copied.source_id == uuid.UUID(assigned["id"])
        _edge(session, f, keeper, child)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assert set(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',CAST(:ids AS uuid[]),'agent')"
                ),
                {"p": f.project, "ids": [keeper, child]},
            )
        ) == {keeper, child}
        operator.remove_marking_assignment(session, f.project, copied.id, actor, key_id=f.marking)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assert not list(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',CAST(:ids AS uuid[]),'agent')"
                ),
                {"p": f.project, "ids": [keeper, child]},
            )
        )


def test_actorless_copy_is_only_a_noop_when_no_protected_source_exists(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    source = _setup(owner_engine, f)
    with Session(owner_engine) as session:
        target = Entity(
            tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name="Keeper"
        )
        session.add(target)
        session.commit()
        settle_markings(owner_engine)
        target_id = target.id
        copy_marking_sources(
            session, project_id=f.project, kind="entity", source_id=source, target_id=target_id
        )
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        operator.assign_marking(
            session,
            f.project,
            f.marking,
            uuid.UUID(f.principal.principal_id),
            target_kind="entity",
            target_id=source,
            operations=["agent"],
        )
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="verified merge initiator"):
            copy_marking_sources(
                session, project_id=f.project, kind="entity", source_id=source, target_id=target_id
            )
        session.rollback()
    with _as(engine, f) as session:
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_private.copy_marking_sources(:p,:actor,CAST(:args AS jsonb))"),
                {"p": f.project, "actor": uuid.UUID(f.principal.principal_id), "args": "{}"},
            )
        session.rollback()


@pytest.mark.parametrize("independent", [False, True])
def test_robot_transfer_retains_source_owned_retraction_and_independent_decisions(
    engine, owner_engine, access_fixture, independent
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        records = [
            Entity(tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=n)
            for n in ("Derived source", "Transferred destination", "Later derivation")
        ]
        session.add_all(records)
        session.flush()
        source, target, child = [row.id for row in records]
        _edge(session, f, root, source)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        session.commit()
        settle_markings(owner_engine)
        copy_marking_sources(
            session, project_id=f.project, kind="entity", source_id=source, target_id=target
        )
        if independent:
            own = operator.assign_marking(
                session,
                f.project,
                f.marking,
                actor,
                target_kind="entity",
                target_id=target,
                operations=["agent"],
            )
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        saved = session.execute(
            text(
                "SELECT a.id,a.assigned_by,p.origin "
                "FROM lodge_private.steward_markings a "
                "JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id "
                "JOIN lodge_private.marking_source_transfers t ON t.copied_source_id=a.id "
                "WHERE a.target_id=:target"
            ),
            {"target": target},
        ).one()
        assert saved.origin == "derived" and saved.assigned_by is None
        _edge(session, f, target, child)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        assert session.scalar(
            text("SELECT removed_at IS NOT NULL FROM lodge_private.steward_markings WHERE id=:id"),
            {"id": saved.id},
        )
        if independent:
            assert session.scalar(
                text("SELECT removed_at IS NULL FROM lodge_private.steward_markings WHERE id=:id"),
                {"id": own["id"]},
            )
    with _as(engine, f) as session:
        denied = set(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',CAST(:ids AS uuid[]),'agent')"
                ),
                {"p": f.project, "ids": [target, child]},
            )
        )
        assert denied == ({target, child} if independent else set())

    if independent:
        with _as(engine, f) as session:
            operator.remove_marking_assignment(
                session, f.project, uuid.UUID(own["id"]), actor, key_id=f.marking
            )
            session.commit()
            settle_markings(owner_engine)
