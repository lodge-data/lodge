"""Property filters must not observe another branch's derived values."""

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology import entity_visibility as visibility_module
from backend.tests.api.ontology.test_ontology_entity_property_filters import (
    _add_entity,
    _listed_names,
    _seed_definitions,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_main_filter_does_not_use_another_branch_property(admin_client, db_session, project):
    _seed_definitions(db_session, project)
    entity = _add_entity(db_session, project, name="Main entity", properties={"enrollment": "100"})
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other values")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        db_session.add(
            OntologyPropertyValue(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                target_kind="entity",
                entity_id=entity.id,
                property_name="enrollment",
                value_type="number",
                raw_text="999",
                value_number=999,
            )
        )
        db_session.commit()
    assert _listed_names(admin_client, project, ["enrollment:eq:999"]) == set()
    assert _listed_names(admin_client, project, ["enrollment:eq:100"]) == {"Main entity"}


@pytest.mark.parametrize("branch_view", [False, True])
@pytest.mark.parametrize("membership_threshold", [1, 512])
def test_filter_and_facets_respect_property_overlay(
    admin_client, db_session, project, branch_view, monkeypatch, membership_threshold
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", membership_threshold)
    _seed_definitions(db_session, project)
    entity = _add_entity(
        db_session, project, name="Main entity", properties={"enrollment": "100", "state": "MAIN"}
    )
    _add_entity(
        db_session,
        project,
        name="Inherited entity",
        properties={"enrollment": "200", "state": "INHERITED"},
    )
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Selected values"
    )
    sibling = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Sibling values"
    )
    db_session.add(branch)
    db_session.add(sibling)
    db_session.commit()
    for selected, number, state in [(branch, 999, "SELECTED"), (sibling, 777, "SIBLING")]:
        with selected_branch_scope(selected.id):
            for key, value, numeric in [
                ("enrollment", str(number), number),
                ("state", state, None),
            ]:
                db_session.add(
                    OntologyPropertyValue(
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                        project_branch_id=selected.id,
                        target_kind="entity",
                        entity_id=entity.id,
                        property_name=key,
                        value_type="number" if numeric is not None else "string",
                        raw_text=value,
                        value_text=value,
                        value_number=numeric,
                    )
                )
            db_session.commit()
    with selected_branch_scope(branch.id):
        _add_entity(
            db_session,
            project,
            name="Physical branch entity",
            properties={"enrollment": "300", "state": "PHYSICAL"},
        )
    headers = {"X-Lodge-Branch-Id": str(branch.id)} if branch_view else {}
    expected = 999 if branch_view else 100
    for number, names in [
        (expected, {"Main entity"}),
        (200, {"Inherited entity"}),
        (300, {"Physical branch entity"} if branch_view else set()),
        (777, set()),
        (100 if branch_view else 999, set()),
    ]:
        response = admin_client.get(
            "/api/ontology/entities",
            params={"project_id": str(project.id), "prop": f"enrollment:eq:{number}"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert {row["canonical_name"] for row in response.json()} == names
        page = admin_client.get(
            "/api/ontology/entities/page",
            params={
                "project_id": str(project.id),
                "entity_type": "school",
                "prop": f"enrollment:eq:{number}",
                "fields": "enrollment",
                "limit": 10,
            },
            headers=headers,
        )
        assert page.status_code == 200, page.text
        assert {row["canonical_name"] for row in page.json()["items"]} == names
    response = admin_client.get(
        "/api/ontology/entities/facets", params={"project_id": str(project.id)}, headers=headers
    )
    assert response.status_code == 200, response.text
    state_facet = next(
        row for row in response.json()["filterable_properties"] if row["key"] == "state"
    )
    assert {row["value"] for row in state_facet["top_values"]} == (
        {"SELECTED", "INHERITED", "PHYSICAL"} if branch_view else {"MAIN", "INHERITED"}
    )

    from sqlalchemy import text

    from backend.modules.ontology.entity_ordering import EntityOrder, ordering_sql
    from backend.modules.ontology.property_filters import (
        parse_property_filters,
        property_filter_text_clauses,
    )
    from backend.modules.ontology.property_values.service import property_definitions_for_project

    with selected_branch_scope(branch.id if branch_view else None):
        definitions = property_definitions_for_project(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )
        clauses, params = property_filter_text_clauses(
            parse_property_filters([f"enrollment:eq:{expected}"]),
            definitions_by_name=definitions,
        )
        params.update(project_id=project.id, tenant_id=project.tenant_id)
        names = (
            db_session.execute(
                text(
                    "SELECT entity_row.canonical_name FROM entities entity_row WHERE "
                    + " AND ".join(clauses)
                ),
                params,
            )
            .scalars()
            .all()
        )
        assert names == ["Main entity"]
        ordering = ordering_sql(
            EntityOrder("enrollment", "asc", "property", "number"),
            boundary=None,
        )
        names = (
            db_session.execute(
                text(
                    f"SELECT entity_row.canonical_name FROM entities entity_row {ordering.join} "
                    "WHERE entity_row.project_id=:project_id "
                    "AND (entity_row.project_branch_id IS NULL "
                    "OR entity_row.project_branch_id=:visible_branch) "
                    f"ORDER BY {ordering.order_clause}"
                ),
                {
                    **ordering.params,
                    "project_id": project.id,
                    "tenant_id": project.tenant_id,
                    "visible_branch": branch.id if branch_view else None,
                },
            )
            .scalars()
            .all()
        )
        assert names == (
            ["Inherited entity", "Physical branch entity", "Main entity"]
            if branch_view
            else ["Main entity", "Inherited entity"]
        )
        from backend.api.network.entity_facets import projected_property_facets
        from backend.core.network.projections import materialize_network_graph_projection

        projection = materialize_network_graph_projection(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        db_session.commit()
        projected = projected_property_facets(
            db_session,
            projection=projection,
            entity_type=None,
        )
        state = next(row for row in projected if row["key"] == "state")
        assert {row["value"] for row in state["values"]} == (
            {"SELECTED", "INHERITED", "PHYSICAL"} if branch_view else {"MAIN", "INHERITED"}
        )

        from backend.core.network.projections import load_projected_graph_window

        hidden_value = 100 if branch_view else 999
        window = load_projected_graph_window(
            db_session,
            projection=projection,
            max_nodes=50,
            max_edges=50,
            property_filters=parse_property_filters([f"enrollment:eq:{hidden_value}"]),
        )
        assert not window.nodes
        matched = load_projected_graph_window(
            db_session,
            projection=projection,
            max_nodes=50,
            max_edges=50,
            property_filters=parse_property_filters([f"enrollment:eq:{expected}"]),
        )
        assert [node["label"] for node in matched.nodes] == ["Main entity"]
