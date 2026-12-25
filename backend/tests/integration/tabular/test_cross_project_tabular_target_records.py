"""A run matches another project's record only when its people may read that record now.

The worker reads without row-level security. A record the owner restricted after
the mapping was saved must not be matched for a run whose approver cannot see it,
and is matched for one whose approver holds its access tuple. Both target loaders
are checked: the preloaded dimension and the per-window lookup for large targets.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import targets
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.apps.test_cross_project_link_endpoint_visibility import (
    db_session as db_session,
)
from backend.tests.integration.apps.test_cross_project_link_endpoint_visibility import (
    linked as linked,
)
from backend.tests.integration.access.test_project_read_access import _define_scope
from backend.tests.support.project_read_world import add_user

pytestmark = pytest.mark.integration

_TEAM_SQL = text(
    "SELECT id FROM entities WHERE project_id = :project AND canonical_name = 'Badgers'"
)


def _restrict_badgers(owner_engine, tenant_id, owner_id) -> tuple[uuid.UUID, uuid.UUID]:
    """Put the owner's team behind a key; return (team id, its access tuple)."""

    dimension, keys = _define_scope(
        owner_engine, SimpleNamespace(tenant=tenant_id, project_a=owner_id), "restricted"
    )
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            owner_id,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["restricted"]}))})
            ),
        )
        team_id = session.execute(_TEAM_SQL, {"project": owner_id}).scalar_one()
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": team_id},
        )
        session.commit()
        assert (
            session.execute(
                text("SELECT access_tuple_id FROM entities WHERE id = :id"), {"id": team_id}
            ).scalar_one()
            == tuple_id
        )
    return team_id, tuple_id


def _admin_seeing(owner_engine, tenant_id, owner_id, tuple_id: uuid.UUID) -> uuid.UUID:
    """An administrator of the tenant who holds the team's access tuple."""

    person = uuid.uuid4()
    with owner_engine.begin() as connection:
        add_user(connection, person, tenant_id, admin=True)
        connection.execute(
            text(
                "INSERT INTO principal_visible_tuples "
                "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                "VALUES (:tenant, :project, 'user', :person, :tuple)"
            ),
            {"tenant": tenant_id, "project": owner_id, "person": str(person), "tuple": tuple_id},
        )
    return person


def _resolve_badgers(owner_engine, project, world, approver: uuid.UUID, budget, monkeypatch):
    """What the run's target loader returns for team ``t1``, as the worker reads it."""

    monkeypatch.setattr(targets, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", budget)
    with Session(owner_engine) as session:
        mapping_row = session.execute(
            text(
                "SELECT id, mapping_config FROM tabular_ontology_mappings "
                "WHERE datatable_id = :table AND status = 'active'"
            ),
            {"table": world.players.id},
        ).one()
        relationship = mapping_row.mapping_config["relationship_mappings"][0]
        resolved = targets._prepare_relationship_target_resolvers(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validation=MappingValidation(
                entity_type="player",
                identity_columns=["player_id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[relationship],
            ),
            rows=RowSource(count=1, factory=lambda: iter(()), columns_factory=None),
            run=SimpleNamespace(actor_id=None, source_transaction_id=None),
            source_mapping=SimpleNamespace(id=mapping_row.id, approved_by=approver),
        )
        (only,) = resolved
        lookup = only.direct_target_entities_by_identity
        if hasattr(lookup, "prefetch"):
            lookup.prefetch({("t1",)})
        target = lookup.get(("t1",))
        return only, (target.id if target is not None else None)


@pytest.mark.parametrize("budget", [10_000_000, 0], ids=["preloaded", "per-window"])
def test_a_restricted_foreign_record_matches_only_for_people_who_may_read_it(
    db_session: Session,  # noqa: F811
    owner_engine,
    project,
    linked,  # noqa: F811
    monkeypatch,
    budget,
) -> None:
    team_id, tuple_id = _restrict_badgers(owner_engine, project.tenant_id, linked.owner.id)
    holder = _admin_seeing(owner_engine, project.tenant_id, linked.owner.id, tuple_id)
    try:
        # The project owner administers both projects but holds no key to the team.
        blocked, blocked_target = _resolve_badgers(
            owner_engine, project, linked, project.owner_id, budget, monkeypatch
        )
        seen, seen_target = _resolve_badgers(
            owner_engine, project, linked, holder, budget, monkeypatch
        )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM principal_visible_tuples WHERE principal_id = :person"),
                {"person": str(holder)},
            )
            connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": holder})

    assert blocked_target is None
    assert seen_target == team_id
    # Either way the relationship reports its unresolved rows without values.
    assert blocked.foreign_unresolved_reason == seen.foreign_unresolved_reason
    assert seen.foreign_unresolved_reason == "target not resolved"
