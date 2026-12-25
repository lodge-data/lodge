"""Dated cohorts are complete before pagination for stored and compact edges."""

from datetime import UTC, datetime

import pytest

from backend.tests.integration.network.network_bundled_fixtures import _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.mark.parametrize(
    "dates,expected",
    [
        ({"valid_at": "2025-12-31T23:59:59Z"}, set()),
        ({"valid_at": "2026-01-01T00:00:00Z"}, {"target", "other"}),
        ({"valid_at": "2026-02-28T19:00:00-05:00"}, {"target", "other"}),
        ({"valid_at": "2026-03-01T00:00:01Z"}, {"other"}),
        ({"valid_from": "2026-04-01T00:00:00Z"}, {"other"}),
        ({"valid_to": "2025-12-31T23:59:59Z"}, set()),
        ({"valid_to": "2026-01-01T00:00:00Z"}, {"target", "other"}),
        (
            {"valid_from": "2025-12-31T00:00:00Z", "valid_to": "2026-01-01T00:00:00Z"},
            {"target", "other"},
        ),
    ],
)
def test_dated_cohort_pages_and_totals(admin_client, db_session, project, dates, expected):
    source, target, other, overlap, *_ = _seed(db_session, project, None)
    overlap.valid_from = datetime(2026, 1, 1, tzinfo=UTC)
    overlap.valid_to = datetime(2026, 3, 1, tzinfo=UTC)
    db_session.add(overlap)
    db_session.commit()
    params = {
        "project_id": str(project.id),
        "relationship_type": "plays",
        "relationship_direction": "incoming",
        "include_total": True,
        "limit": 1,
        "order_by": "name",
        **dates,
    }
    ids = []
    names = []
    for _ in range(3):
        response = admin_client.post(
            "/api/ontology/entities/page", params=params, json={"entity_ids": [str(source.id)]}
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == len(expected)
        ids.extend(row["id"] for row in page["items"])
        names.extend(row.get("canonical_name") for row in page["items"])
        if not page["has_more"]:
            break
        assert page["next_cursor"]
        params["cursor"] = page["next_cursor"]
    assert len(ids) == len(set(ids)) == len(expected), names
    assert set(ids) == {str({"target": target, "other": other}[key].id) for key in expected}
    # The same dates apply to source selection, not just the incoming directory.
    params.pop("cursor", None)
    params["relationship_direction"] = "outgoing"
    response = admin_client.get("/api/ontology/entities/page", params=params)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["items"]] == ([str(source.id)] if expected else [])


@pytest.mark.parametrize(
    "dates",
    [
        {"valid_at": "2026-01-01T00:00:00"},
        {"valid_from": "2026-01-01"},
        {"valid_to": "not-a-date"},
        {"valid_from": "2026-02-01T00:00:00Z", "valid_to": "2026-01-01T00:00:00Z"},
    ],
)
def test_dated_cohort_rejects_ambiguous_or_invalid_dates(admin_client, project, dates):
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "relationship_type": "plays", **dates},
    )
    assert response.status_code == 422, response.text


def test_dates_require_relationship_type(admin_client, project):
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "valid_at": "2026-01-01T00:00:00Z"},
    )
    assert response.status_code == 422, response.text


def test_dated_cohort_keeps_merged_endpoint_history(admin_client, db_session, project):
    import backend.modules.ontology.identity_resolution as ir
    from backend.models.knowledge.entities import Entity, EntityRelationship
    from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
    from backend.tests.unit.ontology.test_identity_resolution_revision_activation import (
        _merge_pairs,
    )

    revision, winners, retired = _merge_pairs(db_session, project, pairs=1)
    db_session.add(
        RelationshipTypeDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="plays",
            display_name="Plays",
            from_entity_type="person",
            to_entity_type=winners[0].entity_type,
            cardinality="many_to_many",
        )
    )
    source = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Dated source",
    )
    db_session.add(source)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source.id,
            to_entity_id=retired[0].id,
            relationship_type="plays",
            review_status="accepted",
            valid_from=datetime(2026, 1, 1, tzinfo=UTC),
            valid_to=datetime(2026, 3, 1, tzinfo=UTC),
        )
    )
    db_session.flush()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    response = admin_client.post(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "relationship_type": "plays",
            "valid_at": "2026-02-01T00:00:00Z",
            "include_total": True,
        },
        json={"entity_ids": [str(winners[0].id)]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert [row["id"] for row in response.json()["items"]] == [str(source.id)]
