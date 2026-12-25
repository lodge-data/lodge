"""Completeness of bounded filtered name pages."""

from typing import Any

import pytest

from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
from backend.models.knowledge.entities import Entity
from backend.tests.integration.misc.test_filtered_name_pages import _make_reader_project_member
from backend.tests.integration.access.test_ontology_entity_reads_access import (
    _as,
    _names,
)
from backend.tests.integration.access.test_ontology_entity_reads_access import (
    world as world,
)
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("case", ["ties", "sparse", "collation"])
def test_candidate_cutoff_falls_back_when_results_are_not_proven(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from sqlalchemy import text

    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    records = []
    for index in range(80):
        name = (
            "Same name"
            if case == "ties"
            else f"a{index:03d}"
            if case == "collation" and index < 3
            else f"Z{index:03d}"
            if case == "collation"
            else f"A{index:03d}"
        )
        value = "guard" if case == "ties" or (case == "collation" and index < 3) else "center"
        records.append(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="athlete",
                canonical_name=name,
                properties={"position": value},
            )
        )
    if case == "sparse":
        records.append(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="athlete",
                canonical_name="Z eligible",
                properties={"position": "guard"},
            )
        )
    with owner_role(session):
        session.add_all(records)
        session.flush()
        session.add_all(
            [
                OntologyPropertyValue(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    target_kind="entity",
                    entity_id=record.id,
                    property_name="position",
                    value_type="string",
                    raw_text=record.properties["position"],
                    value_text=record.properties["position"],
                )
                for record in records
            ]
        )
        session.flush()
    session.commit()
    collation_earlier = session.execute(text("SELECT 'a000' < 'Z003'")).scalar_one()
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=2,
        effective_limit=2,
        include_all=True,
        prop=("position:eq:guard",),
        order_by="name",
    )
    original = page_compute.filtered_name_page
    attempts: list[bool] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        page = original(*args, **kwargs)
        attempts.append(page is not None)
        return page

    with _as(world):
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        result, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
        monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
        expected, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
    assert attempts == [case == "collation" and collation_earlier]
    assert result == expected
    assert _names(result["items"]) == (
        {"Same name"}
        if case == "ties"
        else {"a000", "a001"}
        if case == "collation"
        else {"Z eligible"}
    )


def test_too_many_branch_owners_fall_back_to_the_full_query(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.entity_order_candidates import MAX_OWNER_ARMS
    from backend.modules.ontology.property_values.service import sync_entity_property_values
    from backend.tests.support.main_membership import create_branch, join_main

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    with owner_role(session):
        session.add(
            OntologyPropertyDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name="position",
                value_type="string",
            )
        )
        session.flush()
        sync_entity_property_values(session, world["open"])
        for index in range(MAX_OWNER_ARMS):
            branch = create_branch(session, project, f"Member {index}")
            join_main(session, project, branch)
        session.flush()
    session.commit()
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=2,
        effective_limit=2,
        include_all=True,
        prop=("position:eq:guard",),
        order_by="name",
    )
    original = page_compute.filtered_name_page
    attempts: list[bool] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        attempts.append(result is not None)
        return result

    with _as(world):
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        page, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
    assert attempts == [False]
    assert _names(page["items"]) == {"Open athlete"}


@pytest.mark.parametrize(
    ("search", "expected_names"),
    [
        ("alp", {"Alpha", "Alpine"}),
        ("%", {"Alpha", "Alpine", "Beta", "Open athlete"}),
        ("_", {"Alpha", "Alpine", "Beta", "Open athlete"}),
        ("   ", {"Alpha", "Alpine", "Beta", "Open athlete"}),
        ("zzz", set()),
    ],
)
def test_searched_filtered_pages_match_the_governed_full_query(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, search: str, expected_names: set[str]
) -> None:
    import backend.api.ontology.entity_page_compute as page_compute
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
    from backend.modules.ontology.property_values.service import sync_entity_property_values
    from backend.tests.integration.access.test_ontology_entity_reads_access import (
        _entity,
        _protect_property,
    )
    from backend.tests.support.guest_access import restrict_entity

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    session.flush()
    records = [world["open"]] + [
        _entity(session, project, name, {"position": "guard"})
        for name in ("Alpha", "Alpine", "Beta")
    ]
    hidden = _entity(session, project, "Alpha hidden", {"position": "guard"})
    restrict_entity(session, world["defined"], hidden.id, "staff")
    secret = _entity(session, project, "Alpha secret", {"position": "guard"})
    with owner_role(session):
        for record in [*records, hidden, secret]:
            sync_entity_property_values(session, record)
        session.flush()
    _protect_property(session, world["defined"], secret.id, "position")
    session.commit()
    original = page_compute.filtered_name_page
    attempts: list[bool] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        page = original(*args, **kwargs)
        attempts.append(page is not None)
        return page

    cursor = None
    seen: list[dict[str, Any]] = []
    with _as(world):
        for _ in range(10):
            query = PageQuery(
                entity_type="athlete",
                view="full",
                projected=("position",),
                requested_limit=2,
                effective_limit=2,
                include_all=True,
                prop=("position:eq:guard",),
                order_by="name",
                search=search,
                cursor=cursor,
            )
            monkeypatch.setattr(page_compute, "filtered_name_page", observed)
            actual, _ = compute_entity_page(
                session, query, project_id=project.id, tenant_id=project.tenant_id
            )
            monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
            expected, _ = compute_entity_page(
                session, query, project_id=project.id, tenant_id=project.tenant_id
            )
            assert actual == expected
            seen.extend(actual["items"])
            cursor = actual["next_cursor"]
            if cursor is None:
                break
        else:
            pytest.fail("searched pages did not finish")
    assert attempts and all(attempts)
    assert _names(seen) == expected_names
    assert len({item["id"] for item in seen}) == len(seen)


def test_name_search_without_property_filters_uses_governed_candidate_page(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.api.ontology.entity_page_compute as page_compute
    from backend.tests.integration.access.test_ontology_entity_reads_access import _entity
    from backend.tests.support.guest_access import restrict_entity

    session, project = world["session"], world["project"]
    _make_reader_project_member(world)
    _entity(session, project, "Alpha one")
    _entity(session, project, "Alpha two")
    hidden = _entity(session, project, "Alpha hidden")
    restrict_entity(session, world["defined"], hidden.id, "staff")
    session.commit()
    query = PageQuery(
        entity_type="athlete",
        view="full",
        projected=(),
        requested_limit=10,
        effective_limit=10,
        include_all=True,
        order_by="name",
        search="Alpha",
    )
    original = page_compute.filtered_name_page
    attempts: list[bool] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        page = original(*args, **kwargs)
        attempts.append(page is not None)
        return page

    with _as(world):
        monkeypatch.setattr(page_compute, "filtered_name_page", observed)
        actual, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
        monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
        expected, _ = compute_entity_page(
            session, query, project_id=project.id, tenant_id=project.tenant_id
        )
    assert attempts == [True]
    assert actual == expected
    assert _names(actual["items"]) == {"Alpha one", "Alpha two"}
