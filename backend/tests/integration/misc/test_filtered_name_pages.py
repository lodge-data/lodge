"""Filtered ordered pages preserve full-query access and branch semantics."""

import uuid
from typing import Any

import pytest

from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
from backend.models.knowledge.entities import Entity
from backend.tests.integration.access.test_ontology_entity_reads_access import (
    _as,
    _entity,
    _names,
    _protect_property,
)
from backend.tests.integration.access.test_ontology_entity_reads_access import (
    world as world,
)
from backend.tests.support.guest_access import owner_role, restrict_entity, restrict_operation

pytestmark = pytest.mark.integration


def _make_reader_project_member(world: dict[str, Any]) -> None:
    """Raise the reader, a viewer of the project, to editor."""
    from backend.modules.permissions.members import member_row
    from backend.modules.permissions.role_lookup import role_id_for_key

    session, project = world["session"], world["project"]
    with owner_role(session):
        member = member_row(
            session, project_id=project.id, user_id=uuid.UUID(world["reader"].principal_id)
        )
        assert member is not None
        member.role_id = role_id_for_key(session, key="editor", tenant_id=None)
        session.add(member)
        session.flush()


@pytest.mark.parametrize("order_by", ["name", "name:desc"])
@pytest.mark.parametrize("projected", [(), ("position",)])
def test_filtered_name_pages_match_full_query_and_access_rules(
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    order_by: str,
    projected: tuple[str, ...],
) -> None:
    from fastapi import HTTPException

    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.entity_ordering import encode_entity_cursor, parse_entity_order
    from backend.modules.ontology.property_values.service import sync_entity_property_values

    project = world["project"]
    _make_reader_project_member(world)
    world["session"].add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    world["session"].flush()
    records = [world["open"]]
    for name in ("Alpha", "Alpha", "Bravo", "Charlie", "Delta"):
        records.append(_entity(world["session"], project, name, {"position": "guard"}))
    hidden = _entity(world["session"], project, "Alpha hidden", {"position": "guard"})
    hidden_id = hidden.id
    restrict_entity(world["session"], world["defined"], hidden.id, "staff")
    secret = _entity(world["session"], project, "Secret", {"position": "guard"})
    with owner_role(world["session"]):
        for record in [*records, hidden, secret]:
            sync_entity_property_values(world["session"], record)
        world["session"].flush()
    _protect_property(world["session"], world["defined"], secret.id, "position")
    world["session"].commit()

    original = page_compute.filtered_name_page
    attempts: list[bool] = []
    statements: list[str] = []
    execute = world["session"].execute

    def record_statement(statement: Any, *args: Any, **kwargs: Any) -> Any:
        sql = str(statement)
        if "ordered_entity_candidates AS MATERIALIZED" in sql:
            statements.append(sql)
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(world["session"], "execute", record_statement)

    def observed(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        attempts.append(result is not None)
        return result

    def read(cursor: str | None = None, offset: int = 0) -> dict[str, Any]:
        query = PageQuery(
            entity_type="athlete",
            view="full",
            projected=projected,
            requested_limit=2,
            effective_limit=2,
            include_all=True,
            prop=("position:eq:guard",),
            order_by=order_by,
            cursor=cursor,
            offset=offset,
        )
        payload, _ = compute_entity_page(
            world["session"], query, project_id=project.id, tenant_id=project.tenant_id
        )
        return payload

    with _as(world):
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        first = read()
        second = read(first["next_cursor"])
        third = read(second["next_cursor"])
        offset_page = read(offset=2)
        assert attempts and all(attempts)
        assert len(statements) == 4
        assert all("proof.candidate_count" in sql for sql in statements)
        assert "ordered_page_cursor AS MATERIALIZED" in statements[1]
        monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
        assert first == read()
        assert second == read(first["next_cursor"])
        assert third == read(second["next_cursor"])
        assert offset_page == read(offset=2)
        hidden_cursor = encode_entity_cursor(
            hidden_id, parse_entity_order(order_by, definitions_by_name={})
        )
        with pytest.raises(HTTPException) as full_error:
            read(hidden_cursor)
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        with pytest.raises(HTTPException) as fast_error:
            read(hidden_cursor)
        assert fast_error.value.status_code == full_error.value.status_code == 422
        assert fast_error.value.detail == full_error.value.detail
    names = _names(first["items"] + second["items"] + third["items"])
    assert names == {"Alpha", "Bravo", "Charlie", "Delta", "Open athlete"}
    assert len(first["items"] + second["items"] + third["items"]) == 6
    assert "Alpha hidden" not in names
    assert "Secret" not in names


def test_large_filtered_name_page_uses_the_full_query(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.property_values.service import sync_entity_property_values

    project = world["project"]
    _make_reader_project_member(world)
    world["session"].add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    world["session"].flush()
    with owner_role(world["session"]):
        assert sync_entity_property_values(world["session"], world["open"]) == 1
        world["session"].flush()
    world["session"].commit()

    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=10,
        effective_limit=10,
        include_all=True,
        prop=("position:eq:guard",),
        order_by="name",
    )
    with _as(world) as session:
        from sqlalchemy import text

        values = (
            session.execute(
                text("SELECT value_text FROM ontology_property_values WHERE entity_id = :id"),
                {"id": world["open"].id},
            )
            .scalars()
            .all()
        )
        assert values == ["guard"]
        page, _ = compute_entity_page(
            session, query, project_id=world["project"].id, tenant_id=world["project"].tenant_id
        )
    assert _names(page["items"]) == {"Open athlete"}
    monkeypatch.setattr(
        page_compute,
        "filtered_name_page",
        lambda *args, **kwargs: pytest.fail("unbounded fast path"),
    )
    with _as(world) as session:
        large, _ = compute_entity_page(
            session,
            replace(query, effective_limit=128, requested_limit=128),
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    assert _names(large["items"]) == {"Open athlete"}


def test_filtered_page_enforces_public_property_disclosure(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.property_values.service import sync_entity_property_values
    from backend.modules.permissions.disclosure import public_disclosure

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    session.flush()
    blocked = _entity(session, project, "Internal athlete", {"position": "guard"})
    other_open = _entity(session, project, "Open second", {"position": "guard"})
    with owner_role(session):
        for record in (world["open"], blocked, other_open):
            sync_entity_property_values(session, record)
        session.flush()
    restrict_operation(
        session,
        world["defined"],
        "entity",
        blocked.id,
        "embed",
        "staff",
        property_name="position",
    )
    session.commit()
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=("position",),
        requested_limit=1,
        effective_limit=1,
        include_all=True,
        prop=("position:eq:guard",),
        order_by="name",
    )
    original = page_compute.filtered_name_page
    proven: list[bool] = []
    statements: list[str] = []
    execute = session.execute

    def capture(statement: Any, *args: Any, **kwargs: Any) -> Any:
        sql = str(statement)
        if "ordered_entity_candidates AS MATERIALIZED" in sql:
            statements.append(sql)
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(session, "execute", capture)

    def observed(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        proven.append(result is not None)
        return result

    with _as(world), public_disclosure():
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        fast, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
        next_query = replace(query, cursor=fast["next_cursor"])
        next_fast, _ = compute_entity_page(
            session, next_query, project_id=project.id, tenant_id=project.tenant_id
        )
        monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
        full, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
        next_full, _ = compute_entity_page(
            session, next_query, project_id=project.id, tenant_id=project.tenant_id
        )
        assert fast == full
        assert next_fast == next_full
        assert _names(fast["items"] + next_fast["items"]) == {"Open athlete", "Open second"}
        assert proven == [True, True]
        assert "ordered_page_cursor AS MATERIALIZED" in statements[1]
        cursor_sql = (
            statements[1]
            .split("ordered_page_cursor AS MATERIALIZED", 1)[1]
            .split("ordered_page_owners AS MATERIALIZED", 1)[0]
        )
        assert (
            "SELECT operation_candidate.id FROM scoped_entities operation_candidate" in cursor_sql
        )
    monkeypatch.setattr(page_compute, "filtered_name_page", original)
    with _as(world):
        signed_in, _ = compute_entity_page(
            session,
            replace(query, requested_limit=10, effective_limit=10),
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    assert _names(signed_in["items"]) == {"Open athlete", "Open second", "Internal athlete"}


def test_filtered_name_pages_respect_main_and_selected_branches(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    import backend.api.ontology.entity_page_compute as page_compute
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.models.project_branches import ProjectBranchChange
    from backend.modules.ontology.property_values.service import sync_entity_property_values
    from backend.tests.support.main_membership import create_branch, join_main

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    session.flush()
    with owner_role(session):
        sync_entity_property_values(session, world["open"])
        session.flush()
    merged = create_branch(session, project, "Merged")
    working = create_branch(session, project, "Working")
    sibling = create_branch(session, project, "Sibling")
    for branch, name in (
        (merged, "Merged athlete"),
        (working, "Working athlete"),
        (sibling, "Sibling athlete"),
    ):
        with selected_branch_scope(branch.id):
            record = Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                entity_type="athlete",
                canonical_name=name,
                mention_count=1,
                properties={"position": "guard"},
            )
            session.add(record)
            session.flush()
            with owner_role(session):
                sync_entity_property_values(session, record)
                session.flush()
                if branch.id == working.id:
                    change = session.execute(
                        select(ProjectBranchChange).where(
                            ProjectBranchChange.branch_id == working.id,
                            ProjectBranchChange.resource_kind == "entity",
                            ProjectBranchChange.resource_id == record.id,
                        )
                    ).scalar_one()
                    change.logical_resource_id = world["open"].id
                    change.change_type = "updated"
                    session.flush()
    join_main(session, project, merged)
    session.commit()
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=20,
        effective_limit=20,
        include_all=True,
        prop=("position:eq:guard",),
        order_by="name",
    )
    original = page_compute.filtered_name_page
    proven: list[bool] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        proven.append(result is not None)
        return result

    for branch, expected in (
        (None, {"Open athlete", "Merged athlete"}),
        (working.id, {"Merged athlete", "Working athlete"}),
    ):
        with _as(world), selected_branch_scope(branch):
            monkeypatch.setattr(page_compute, "filtered_name_page", observed)
            fast, _ = compute_entity_page(
                session, query, project_id=project.id, tenant_id=project.tenant_id
            )
            monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
            full, _ = compute_entity_page(
                session, query, project_id=project.id, tenant_id=project.tenant_id
            )
        assert fast == full
        assert _names(fast["items"]) == expected
    assert proven == [True, True]
