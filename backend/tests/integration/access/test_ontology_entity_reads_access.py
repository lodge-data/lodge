"""Entity list, page, batch, cohort-batch and identifier reads under canonical access.

These readers used to apply subject scopes, marking assignments and
``__lodge_policy__`` blocks themselves. They now rely on row-level security for
reads (records and protected values) and on the canonical operation
requirements for every other operation, plus ``embed`` for a public read. Every
restriction below is configured as an access tuple, a protected-value rule or an
operation contribution, exactly as the rules engine writes them.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlmodel import Session

from backend.api.ontology.entity_batch_visibility import timeseries_batch_entities
from backend.api.ontology.entity_hydration import hydrate_entity_rows, visible_entities
from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.identifier_claims.resolution import resolve_identifier_values
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access import record_admission
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.api.misc.identifier_resolve_helpers import NAMESPACE, _claim
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _entity(
    session: Session, project: Project, name: str, properties: dict[str, Any] | None = None
) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="athlete",
        canonical_name=name,
        mention_count=1,
        properties=properties or {},
    )
    session.add(entity)
    session.flush()
    return entity


def _protect_property(session: Session, defined: AthleteKeys, target: uuid.UUID, name: str) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["staff"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, defined.project_id, AssetKind.ENTITY, target, uuid.uuid4(), {name: requirement}
        )

    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(session):
            yield session

    drain(system_session)  # type: ignore[arg-type]


@pytest.fixture
def world(db_session: Session, project: Project, normal_user: User) -> dict[str, Any]:
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "team", ["staff", "analyst", "public"])
    open_record = _entity(db_session, project, "Open athlete", {"position": "guard"})
    staff_only = _entity(db_session, project, "Staff athlete", {"position": "center"})
    restrict_entity(db_session, defined, staff_only.id, "staff")
    return {
        "session": db_session,
        "project": project,
        "defined": defined,
        "reader": AccessPrincipal("user", str(normal_user.id)),
        "open": open_record,
        "staff_only": staff_only,
    }


@contextmanager
def _as(world: dict[str, Any]) -> Iterator[Session]:
    project = world["project"]
    with tenant_scope(project.tenant_id), principal_scope(world["reader"]):
        yield world["session"]


def _page(session: Session, project: Project, **overrides: Any) -> dict[str, Any]:
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=50,
        effective_limit=50,
        include_all=True,
        include_total=True,
        **overrides,
    )
    payload, _ = compute_entity_page(
        session, query, project_id=project.id, tenant_id=project.tenant_id
    )
    return payload


def _names(rows: list[dict[str, Any]]) -> set[str]:
    return {str(row["canonical_name"]) for row in rows}


def test_page_and_batch_hide_restricted_records_until_the_reader_is_cleared(
    world: dict[str, Any],
) -> None:
    project = world["project"]
    ids = [world["open"].id, world["staff_only"].id]
    with _as(world) as session:
        page = _page(session, project)
        batch = visible_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            include_all=True,
        )
    assert _names(page["items"]) == {"Open athlete"}
    assert page["total"] == 1
    assert [entity.id for entity in batch] == [world["open"].id]

    grant_principal(world["session"], world["defined"], world["reader"], "staff")
    with _as(world) as session:
        page = _page(session, project)
        batch = visible_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            include_all=True,
        )
    assert _names(page["items"]) == {"Open athlete", "Staff athlete"}
    assert page["total"] == 2
    assert [entity.id for entity in batch] == ids


def test_a_property_filter_cannot_match_on_a_value_the_reader_cannot_see(
    world: dict[str, Any],
) -> None:
    project = world["project"]
    with _as(world) as session:
        filtered = _page(session, project, prop=("position:eq:center",))
    assert filtered["items"] == []
    assert filtered["total"] == 0


def test_protected_values_rejoin_only_for_cleared_readers(world: dict[str, Any]) -> None:
    project = world["project"]
    salaried = _entity(world["session"], project, "Salaried", {"salary": 100, "team": "A"})
    _protect_property(world["session"], world["defined"], salaried.id, "salary")

    with _as(world) as session:
        uncleared = hydrate_entity_rows(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[salaried.id],
            view="full",
            fields=("salary", "team"),
        )
    # A protected value withholds the record's mirrors from an uncleared
    # reader; the listing then shows no value at all, never a placeholder.
    assert all("salary" not in (row.get("properties") or {}) for row in uncleared)

    grant_principal(world["session"], world["defined"], world["reader"], "staff")
    with _as(world) as session:
        cleared = hydrate_entity_rows(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[salaried.id],
            view="full",
            fields=("salary", "team"),
        )
    assert cleared[0]["properties"] == {"salary": 100, "team": "A"}


def test_an_aggregate_only_restriction_leaves_reads_and_hides_aggregates(
    world: dict[str, Any],
) -> None:
    project = world["project"]
    no_aggregates = _entity(world["session"], project, "No aggregates")
    restrict_operation(
        world["session"], world["defined"], "entity", no_aggregates.id, "aggregate", "analyst"
    )
    ids = [world["open"].id, no_aggregates.id]
    with _as(world) as session:
        response, readable, summarized = timeseries_batch_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            has_summary=True,
            include_snapshot=True,
        )
        summary_only, _, _ = timeseries_batch_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            has_summary=True,
            include_snapshot=False,
        )
    assert [entity.id for entity in response] == ids
    assert [entity.id for entity in readable] == ids
    assert [entity.id for entity in summarized] == [world["open"].id]
    assert [entity.id for entity in summary_only] == [world["open"].id]

    grant_principal(world["session"], world["defined"], world["reader"], "analyst")
    with _as(world) as session:
        _, _, summarized = timeseries_batch_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            has_summary=True,
            include_snapshot=True,
        )
    assert [entity.id for entity in summarized] == ids


def test_an_agent_field_restriction_is_removed_from_agent_rows_only(
    world: dict[str, Any],
) -> None:
    project = world["project"]
    record = _entity(world["session"], project, "Agent field", {"injury": "knee", "team": "B"})
    restrict_operation(
        world["session"],
        world["defined"],
        "entity",
        record.id,
        "agent",
        "analyst",
        property_name="injury",
    )
    with _as(world) as session:
        read_rows = hydrate_entity_rows(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[record.id],
            view="full",
            fields=("injury", "team"),
        )
        agent_rows = hydrate_entity_rows(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[record.id],
            view="full",
            fields=("injury", "team"),
            operation="agent",
        )
    assert read_rows[0]["properties"] == {"injury": "knee", "team": "B"}
    assert agent_rows[0]["properties"] == {"team": "B"}


def test_an_embed_only_restriction_hides_the_record_in_a_public_read(
    world: dict[str, Any],
) -> None:
    project = world["project"]
    internal = _entity(world["session"], project, "Internal athlete")
    restrict_operation(world["session"], world["defined"], "entity", internal.id, "embed", "public")

    with _as(world) as session:
        signed_in = _page(session, project)
        with public_disclosure():
            public = _page(session, project)
            public_rows = hydrate_entity_rows(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_ids=[internal.id],
                view="summary",
                fields=(),
            )
    assert "Internal athlete" in _names(signed_in["items"])
    assert "Internal athlete" not in _names(public["items"])
    assert public["total"] == signed_in["total"] - 1
    assert public_rows == []


def test_identifier_resolution_answers_only_with_readable_entities(
    world: dict[str, Any],
) -> None:
    session = world["session"]
    project = world["project"]
    shown = _entity(session, project, "Claimed open")
    hidden = _entity(session, project, "Claimed staff")
    # Claims are written while the records are still open; a writer cannot
    # attach a child row to a parent it cannot read.
    _claim(session, project, shown, "open-1")
    _claim(session, project, hidden, "staff-1")
    session.flush()
    restrict_entity(session, world["defined"], hidden.id, "staff")

    def resolve() -> dict[str, list[Any]]:
        with _as(world) as reader_session:
            return resolve_identifier_values(
                reader_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                namespace_name=NAMESPACE,
                normalized_values=["open-1", "staff-1"],
                entity_type=None,
            )

    before = resolve()
    assert [c.entity_id for c in before["open-1"]] == [shown.id]
    assert before["staff-1"] == []

    grant_principal(session, world["defined"], world["reader"], "staff")
    after = resolve()
    assert [c.entity_id for c in after["staff-1"]] == [hidden.id]


def _profile(session: Session, entity: Entity) -> EntityProfile:
    profile = EntityProfile(
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        entity_id=entity.id,
        display_name=entity.canonical_name,
        profile_properties=dict(entity.properties or {}),
        source_fingerprint="test",
    )
    session.add(profile)
    session.flush()
    return profile


def test_a_public_page_filters_every_profile_with_one_batch_of_refusals(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = world["project"]
    records = [
        _entity(world["session"], project, f"Profiled {index}", {"injury": "knee", "team": "B"})
        for index in range(5)
    ]
    for record in records:
        _profile(world["session"], record)
    restricted = records[2]
    restrict_operation(
        world["session"],
        world["defined"],
        "entity",
        restricted.id,
        "embed",
        "public",
        property_name="injury",
    )
    batches: list[int] = []
    counted = record_admission.denied_operations

    def counting(*args: Any, **kwargs: Any) -> Any:
        batches.append(len(args[3]))
        return counted(*args, **kwargs)

    monkeypatch.setattr(record_admission, "denied_operations", counting)

    # The project owner reads every record; the public read still needs ``embed``.
    owner = AccessPrincipal("user", str(project.owner_id))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(owner),
        public_disclosure(),
    ):
        rows = hydrate_entity_rows(
            world["session"],
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[record.id for record in records],
            view="full",
            fields=(),
        )

    by_id = {uuid.UUID(str(row["id"])): row for row in rows}
    assert set(by_id) == {record.id for record in records}
    assert by_id[restricted.id]["profile"]["properties"] == {"team": "B"}
    assert "injury" not in by_id[restricted.id]["properties"]
    for record in records:
        if record.id != restricted.id:
            assert by_id[record.id]["profile"]["properties"] == {"injury": "knee", "team": "B"}
    # The page and the profile filter share one batch of refusals, not one per record.
    assert batches and all(size == len(records) for size in batches), batches
