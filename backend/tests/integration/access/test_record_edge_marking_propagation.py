"""The lineage front door hands markings to the database propagation hooks."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings

pytestmark = pytest.mark.integration


def _denied(engine, f, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    with _as(engine, f) as session:
        return set(
            session.execute(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":p,'entity',CAST(:ids AS uuid[]),'agent')"
                ),
                {"p": f.project, "ids": ids},
            ).scalars()
        )


def test_record_edge_carries_a_source_marking_to_the_derived_record(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        derived = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="record",
            canonical_name="Derived record",
        )
        session.add(derived)
        session.commit()
        derived_id = derived.id
    with _as(engine, f) as session:
        assignment = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        session.commit()
    assert _denied(engine, f, [derived_id]) == set()

    with _as(engine, f) as session:
        first = record_edge(
            session,
            upstream_kind=AssetKind.ENTITY,
            upstream_id=root,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=derived_id,
            edge_type="derived_from",
            tenant_id=f.tenant,
        )
        again = record_edge(
            session,
            upstream_kind=AssetKind.ENTITY,
            upstream_id=root,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=derived_id,
            edge_type="derived_from",
            tenant_id=f.tenant,
        )
        assert again.id == first.id
        session.commit()
    settle_markings(owner_engine)

    assert _denied(engine, f, [derived_id]) == {derived_id}
    with Session(owner_engine) as session:
        derived_sources = session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.steward_markings WHERE project_id=:p "
                "AND target_id=:t AND removed_at IS NULL"
            ),
            {"p": f.project, "t": derived_id},
        )
    assert derived_sources == 1

    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assignment["id"]), actor, key_id=f.marking
        )
        session.commit()
    settle_markings(owner_engine)
    assert _denied(engine, f, [derived_id]) == set()
