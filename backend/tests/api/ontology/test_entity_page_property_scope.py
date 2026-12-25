"""A typed page filters its own records without dropping large directories."""

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.api.ontology import entity_page_compute as page_compute
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology.property_values.service import sync_entity_property_values


def _seed(session: Session, project: Project) -> None:
    session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="region", value_type="string"
        )
    )
    session.flush()
    for index, region in enumerate(("WI", "MN", "WI")):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="organization",
            canonical_name=f"Organization {index}",
            properties={"region": region},
            mention_count=1,
        )
        session.add(entity)
        session.flush()
        sync_entity_property_values(session, entity)
    session.commit()


@pytest.mark.parametrize("scope_limit", [2, 8])
@pytest.mark.parametrize("membership_threshold", [1, 512])
@pytest.mark.parametrize("order_by", ["mention_count", "name", "created_at", "updated_at"])
def test_typed_page_preserves_filters_and_all_rows_when_scope_overflows(
    admin_client,
    db_session: Session,
    project: Project,
    monkeypatch,
    scope_limit,
    membership_threshold,
    order_by,
):
    _seed(db_session, project)
    # Exercise the full-scope fallback; bounded name pages have separate tests.
    monkeypatch.setattr(page_compute, "filtered_name_page", lambda *args, **kwargs: None)
    monkeypatch.setattr(page_compute, "_MAX_PROPERTY_SCOPE_ENTITIES", scope_limit)
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", membership_threshold)
    queries = []
    engine = db_session.get_bind()

    def observed(_conn, _cur, statement, _params, _ctx, _many):
        if "FROM ontology_property_values property_value_0" in statement:
            queries.append(statement)

    event.listen(engine, "before_cursor_execute", observed)
    try:
        response = admin_client.get(
            "/api/ontology/entities/page",
            params={
                "project_id": str(project.id),
                "entity_type": "organization",
                "prop": "region:in:WI",
                "fields": "region",
                "limit": 10,
                "order_by": order_by,
            },
        )
    finally:
        event.remove(engine, "before_cursor_execute", observed)
    assert response.status_code == 200, response.text
    assert {item["canonical_name"] for item in response.json()["items"]} == {
        "Organization 0",
        "Organization 2",
    }
    assert queries
    if scope_limit == 8:
        assert all("scoped_value" in query for query in queries)
        assert all("lodge_property_value_candidate_ids" not in query for query in queries)
    else:
        assert any("lodge_property_value_candidate_ids" in query for query in queries)
