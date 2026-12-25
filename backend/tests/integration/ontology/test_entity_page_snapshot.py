"""A projected page can carry separately governed temporal values in one read."""

from datetime import UTC, datetime

import pytest

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("branch_copy", [False, True])
def test_page_snapshot_preserves_source_backed_values_and_provenance(
    admin_client, db_session, project, monkeypatch, branch_copy
):
    from backend.modules.ontology.timeseries import snapshot
    from tests.integration.tabular.test_timeseries_equivalent_cache import duplicate_mapping

    source, _ = duplicate_mapping(db_session, project, monkeypatch)
    entity_id = source.entity_id
    headers = {}
    if branch_copy:
        from backend.core.ontology.branch_scope import selected_branch_scope
        from backend.models.project_branches import ProjectBranch
        from backend.modules.project_branches.copy_on_write import ensure_working_copy

        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="snapshot-directory"
        )
        db_session.add(branch)
        db_session.commit()
        original = db_session.get(Entity, entity_id)
        with selected_branch_scope(branch.id):
            working = ensure_working_copy(
                db_session, original, resource_kind="entity", display_name=original.canonical_name
            )
            db_session.commit()
            entity_id = working.id
        headers = {"X-Lodge-Branch-Id": str(branch.id)}

    def unexpected_scan(*args, **kwargs):
        pytest.fail("The projected directory must reuse the current source cache")

    monkeypatch.setattr(snapshot, "query_datatable", unexpected_scan)
    as_of = "2023-02-01T00:00:00Z"
    expected = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        headers=headers,
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(entity_id)],
            "property_names": ["score"],
            "as_of": as_of,
        },
    )
    assert expected.status_code == 200, expected.text
    page = admin_client.get(
        "/api/ontology/entities/page",
        headers=headers,
        params={
            "project_id": str(project.id),
            "fields": ["score"],
            "snapshot_as_of": as_of,
        },
    )
    assert page.status_code == 200, page.text
    item = next(row for row in page.json()["items"] if row["id"] == str(entity_id))
    values = item["timeseries_snapshot"]["values"]
    assert values == expected.json()["items"][0]["values"]
    assert len(values) == 1
    assert values[0]["value"] == 3.0
    # The superseded mapping remains evidence but is no longer a live source.
    assert values[0]["source_count"] == 1


def test_page_snapshot_matches_batch_without_overwriting_static_properties(
    admin_client,
    db_session,
    project,
    monkeypatch,
):
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name="Meter",
        properties={"reading": 1},
    )
    db_session.add(entity)
    db_session.flush()
    observation = EntityTimeSeriesObservation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        property_name="reading",
        observed_at=datetime(2025, 1, 1, tzinfo=UTC),
        value=2,
        value_type="number",
        deduplication_key="first-reading",
        evidence="Measured reading",
    )
    db_session.add(observation)
    db_session.commit()
    as_of = "2025-02-01T00:00:00Z"
    expected = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(entity.id)], "property_names": ["reading"], "as_of": as_of},
    )
    assert expected.status_code == 200, expected.text
    from backend.api.ontology import entity_hydration

    def no_full_load(*args, **kwargs):
        raise AssertionError("Projected snapshot must reuse its hydrated entities")

    monkeypatch.setattr(entity_hydration, "entities_by_id", no_full_load)
    page = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "record",
            "fields": ["reading"],
            "snapshot_as_of": as_of,
        },
    )
    assert page.status_code == 200, page.text
    item = next(row for row in page.json()["items"] if row["id"] == str(entity.id))
    assert item["properties"] == {"reading": 1}
    assert item["timeseries_snapshot"]["values"] == expected.json()["items"][0]["values"]
    assert item["timeseries_snapshot"]["values"][0]["value"] == 2


def test_page_snapshot_reads_only_explicit_temporal_fields(admin_client, db_session, project):
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name="Meter",
        properties={"label": "North", "reading": 1},
    )
    db_session.add(entity)
    db_session.flush()
    for property_name, value in (("label", "Old north"), ("reading", 2)):
        db_session.add(
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                property_name=property_name,
                observed_at=datetime(2025, 1, 1, tzinfo=UTC),
                value=value,
                value_type="number" if property_name == "reading" else "string",
                deduplication_key=f"explicit-{property_name}",
                evidence="Measured value",
            )
        )
    db_session.commit()

    page = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "record",
            "fields": ["label", "reading"],
            "snapshot_fields": ["reading"],
            "snapshot_as_of": "2025-02-01T00:00:00Z",
        },
    )

    assert page.status_code == 200, page.text
    item = next(row for row in page.json()["items"] if row["id"] == str(entity.id))
    assert item["properties"] == {"label": "North", "reading": 1}
    assert [value["property_name"] for value in item["timeseries_snapshot"]["values"]] == [
        "reading"
    ]


@pytest.mark.parametrize(
    ("kind", "status"),
    [("bad_request", 400), ("not_found", 404), ("gone", 410), ("query_failed", 500)],
)
def test_page_snapshot_reports_read_failures_instead_of_empty_values(
    admin_client, project, monkeypatch, kind, status
):
    from backend.api.ontology import entity_hydration
    from backend.modules.ontology.timeseries import TimeSeriesReadError

    def failed_read(*args, **kwargs):
        raise TimeSeriesReadError(kind, "Snapshot source is unavailable")

    monkeypatch.setattr(entity_hydration, "read_entities_timeseries_snapshot", failed_read)
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "fields": ["reading"],
            "snapshot_as_of": "2025-02-01T00:00:00Z",
        },
    )
    assert response.status_code == status, response.text
    assert response.json()["detail"] == "Snapshot source is unavailable"


@pytest.mark.parametrize(
    "options",
    [
        {"snapshot_as_of": "2025-02-01T00:00:00Z"},
        {"snapshot_as_of": "2025-02-01T00:00:00Z", "view": "summary", "fields": ["reading"]},
        {"snapshot_as_of": "2025-02-01T00:00:00", "fields": ["reading"]},
        {"snapshot_fields": ["reading"], "fields": ["reading"]},
    ],
)
def test_page_snapshot_requires_bounded_fields_and_zoned_time(admin_client, project, options):
    response = admin_client.get(
        "/api/ontology/entities/page", params={"project_id": str(project.id), **options}
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("scope", ["object", "properties"])
def test_page_snapshot_does_not_disclose_policy_denied_values(
    user_client,
    normal_user,
    db_session,
    project,
    scope,
):
    from backend.modules.permissions import add_member
    from backend.tests.integration.access.test_operation_runs_access import _protect_property
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name="Restricted meter",
        properties={"reading": "static-secret"},
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        EntityTimeSeriesObservation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="reading",
            observed_at=datetime(2025, 1, 1, tzinfo=UTC),
            value="temporal-secret",
            value_type="string",
            deduplication_key="restricted-reading",
            evidence="Measured reading",
        )
    )
    db_session.flush()
    keys = define_dimension(db_session, project, "snapshot", ["staff"])
    if scope == "object":
        restrict_entity(db_session, keys, entity.id, "staff")
    else:
        _protect_property(db_session, keys, entity, "reading", "staff")
    db_session.commit()
    response = user_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "record",
            "fields": ["reading"],
            "snapshot_as_of": "2025-02-01T00:00:00Z",
        },
    )
    assert response.status_code == 200, response.text
    assert "temporal-secret" not in response.text
    assert "static-secret" not in response.text
    items = response.json()["items"]
    assert len(items) == (0 if scope == "object" else 1)
    for item in items:
        values = item["timeseries_snapshot"]["values"]
        assert values == []
