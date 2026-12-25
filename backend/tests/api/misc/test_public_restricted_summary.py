"""Public summary reads enforce embed restrictions on real time-series inputs."""

from contextlib import contextmanager

import pytest
from sqlalchemy import select, text

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries import summary_integrity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.integration.misc.test_summary_subset_equivalence import (  # noqa: F401
    PROPERTIES,
    published,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
)
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as redis_client_fixture
from backend.workers import summary_integrity as worker

pytestmark = pytest.mark.integration


@pytest.fixture
def redis_backend():
    yield from redis_client_fixture.__wrapped__()


@pytest.mark.parametrize(
    "restriction",
    [
        "entity_field",
        "table_field",
        "table_source_field",
        "table_read_field",
        "table",
        "mapping",
        "row_table",
    ],
)
def test_public_read_withholds_embed_restricted_source_field(
    publisher,
    visitor,
    db_session,
    project,
    admin_user,
    published,  # noqa: F811
    monkeypatch,
    restriction,
    redis_backend,
):
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    source = db_session.execute(select(EntityTimeSeriesSourceRef)).scalars().first()
    assert source is not None
    entity_id = str(source.entity_id)
    keys = define_dimension(db_session, project, "release", ["staff"])
    if restriction == "row_table":
        with owner_role(db_session):
            db_session.execute(
                text(
                    "UPDATE data_tables SET columns=CAST(columns AS jsonb) || "
                    '\'[{"name":"__lodge_access_sources","type":"TEXT"}]\'::jsonb '
                    "WHERE id=:id"
                ),
                {"id": source.datatable_id},
            )
    elif restriction == "table_read_field":
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
        )
        with owner_role(db_session):
            tuple_id = intern_requirements(db_session, project.id, requirement)
            db_session.execute(
                text(
                    "INSERT INTO access_column_requirements "
                    "(tenant_id, project_id, datatable_id, column_name, access_tuple_id) "
                    "VALUES (:tenant, :project, :table, 'points', :tuple)"
                ),
                {
                    "tenant": project.tenant_id,
                    "project": project.id,
                    "table": source.datatable_id,
                    "tuple": tuple_id,
                },
            )
        grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")
    else:
        if restriction == "table_source_field":
            # The materialized definition is pinned even if the current mapping changes.
            with owner_role(db_session):
                db_session.execute(
                    text(
                        "UPDATE data_tables SET columns=CAST(columns AS jsonb) || "
                        '\'[{"name":"points_raw","type":"DOUBLE"}]\'::jsonb '
                        "WHERE id=:id"
                    ),
                    {"id": source.datatable_id},
                )
                db_session.execute(
                    text(
                        "UPDATE entity_timeseries_property_definitions "
                        "SET value_column='points_raw' WHERE mapping_id=:id "
                        "AND property_name='points'"
                    ),
                    {"id": source.mapping_id},
                )
        kind, target = {
            "entity_field": ("entity", source.entity_id),
            "table_field": ("datatable", source.datatable_id),
            "table_source_field": ("datatable", source.datatable_id),
            "table": ("datatable", source.datatable_id),
            "mapping": ("tabular_ontology_mapping", source.mapping_id),
        }[restriction]
        restrict_operation(
            db_session,
            keys,
            kind,
            target,
            "embed",
            "staff",
            property_name=(
                "points_raw"
                if restriction == "table_source_field"
                else "points"
                if restriction.endswith("field")
                else None
            ),
        )
    db_session.commit()
    commit_boundary(db_session)
    cache = redis_backend

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(summary_integrity, "cache_client", lambda: cache)
    monkeypatch.setattr(worker, "cache_client", lambda: cache)
    monkeypatch.setattr(worker.runtime, "get_session", system_session)
    monkeypatch.setattr(worker.verify_summary_integrity, "send", worker.verify_summary_integrity.fn)
    body = {
        "entity_ids": [],
        "cohort": {"entity_type": "person", "view": "summary", "limit": 100},
        "as_of": "2026-07-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": PROPERTIES,
        "history_summary": {
            "start": "2025-08-01T00:00:00Z",
            "end": "2026-07-31T00:00:00Z",
            "anchor_property": "season",
            "group_by": ["team", "season"],
            "timestamp_mode": "none",
            "include_source_refs": True,
        },
    }
    path = "/ontology/entities/timeseries-snapshot/batch"

    def public():
        return visitor.post(f"/api/public-apps/{token}{path}", json=body)

    initial = public()
    assert initial.status_code == 503, initial.text
    assert initial.json()["detail"]["code"] == "summary_projection_warming"
    response = public()
    if restriction == "row_table":
        assert response.status_code == 503, response.text
        assert response.json()["detail"]["code"] == "summary_projection_unavailable"
        explicit = {**body, "cohort": None, "entity_ids": [entity_id]}
        explicit_response = visitor.post(f"/api/public-apps/{token}{path}", json=explicit)
        assert explicit_response.status_code == 503, explicit_response.text
        scalar = visitor.get(
            f"/api/public-apps/{token}/ontology/entities/{entity_id}/timeseries/points",
            params={"start": "2025-08-01T00:00:00Z", "end": "2026-07-31T00:00:00Z"},
        )
        assert scalar.status_code == 503, scalar.text
        return
    assert response.status_code == 200, response.text
    public_items = [item for item in response.json()["items"] if item["entity_id"] == entity_id]
    if restriction in {"table", "mapping"}:
        assert not public_items
    else:
        assert len(public_items) == 1
        assert all("points" not in summary["values"] for summary in public_items[0]["summaries"])
        assert any("minutes" in summary["values"] for summary in public_items[0]["summaries"])
    explicit = {**body, "cohort": None, "entity_ids": [entity_id]}
    explicit_response = visitor.post(f"/api/public-apps/{token}{path}", json=explicit)
    assert explicit_response.status_code == 200, explicit_response.text
    explicit_items = explicit_response.json()["items"]
    if restriction in {"table", "mapping"}:
        assert not explicit_items or all(not item["summaries"] for item in explicit_items)
    else:
        assert all(
            "points" not in summary["values"]
            for item in explicit_items
            for summary in item["summaries"]
        )
    scalar = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{entity_id}/timeseries/points",
        params={"start": "2025-08-01T00:00:00Z", "end": "2026-07-31T00:00:00Z"},
    )
    assert scalar.status_code in {200, 404}, scalar.text
    if scalar.status_code == 200:
        assert not scalar.json()["points"]
    signed = publisher.post(f"/api{path}", params={"project_id": str(project.id)}, json=body)
    if signed.status_code == 503:
        assert signed.json()["detail"]["code"] == "summary_projection_warming"
        signed = publisher.post(f"/api{path}", params={"project_id": str(project.id)}, json=body)
    assert signed.status_code == 200, signed.text
    signed_item = next(item for item in signed.json()["items"] if item["entity_id"] == entity_id)
    assert any("points" in summary["values"] for summary in signed_item["summaries"])
