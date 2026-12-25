"""Projected reads preserve access decisions without loading unrelated values."""

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.read_model_entity_summaries import (
    entity_projections_by_id,
    fast_projected_properties_sql,
    projected_properties_by_id,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity

pytestmark = pytest.mark.integration


def test_projection_sql_rejects_untrusted_aliases():
    with pytest.raises(ValueError, match="Unsupported fast entity projection alias"):
        fast_projected_properties_sql(
            "entities; DROP TABLE entities",
            ["value"],  # type: ignore[arg-type]
        )


def test_projection_sql_supports_legacy_json_storage(db_session):
    db_session.execute(
        text("CREATE TEMP TABLE legacy_entity_projection (properties json NOT NULL) ON COMMIT DROP")
    )
    db_session.execute(
        text(
            "INSERT INTO legacy_entity_projection (properties) VALUES (CAST(:properties AS json))"
        ),
        {"properties": json.dumps({"requested": "visible", "metadata": {"properties": {}}})},
    )
    expression, params = fast_projected_properties_sql(
        "projected_source", ["requested", "metadata"]
    )
    projection = db_session.execute(
        text(f"SELECT {expression} FROM legacy_entity_projection projected_source"), params
    ).scalar_one()
    assert projection == {"requested": "visible", "metadata": {"properties": {}}}


def test_fast_projection_preserves_null_and_missing_without_key_enumeration(db_session):
    db_session.execute(
        text("CREATE TEMP TABLE fast_entity_projection (properties json NOT NULL) ON COMMIT DROP")
    )
    db_session.execute(
        text("INSERT INTO fast_entity_projection VALUES (CAST(:properties AS json))"),
        {"properties": json.dumps({"null_value": None, "nested": {"value": 1}})},
    )
    fields = ["null_value", "nested", "missing", *[f"extra_{index}" for index in range(61)]]
    projection_sql, params = fast_projected_properties_sql("projected_source", fields)

    assert "jsonb_object_keys" not in projection_sql
    assert projection_sql.count("jsonb_build_object") == 2
    projection = db_session.execute(
        text(f"SELECT {projection_sql} FROM fast_entity_projection projected_source"),
        params,
    ).scalar_one()

    assert projection == {"null_value": None, "nested": {"value": 1}}


def seed(session, project, properties):
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name="Projected record",
        properties=properties,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def read(session, project, ids, fields):
    return entity_projections_by_id(
        session, ids, project_id=project.id, tenant_id=project.tenant_id, fields=fields
    )


def read_page(session, project, ids, fields):
    visibility = visibility_module.entity_visibility(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[*ids, uuid.uuid4()],
        include_projected_properties=True,
    )
    return visibility.page(
        order=parse_entity_order("name", definitions_by_name={}),
        limit=10,
        projected_fields=fields,
    )


def test_projection_preserves_missing_null_nested_values_and_session_entity(
    db_session, project, monkeypatch
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    properties = {
        "null_value": None,
        "nested": {"list": [1, None, "full value"]},
        "unrelated": "large unrequested value" * 1000,
    }
    entity = seed(db_session, project, properties)
    projected = read(db_session, project, [entity.id], ["null_value", "nested", "missing"])[0]
    assert projected.properties == {"null_value": None, "nested": properties["nested"]}
    assert (
        read_page(db_session, project, [entity.id], ["null_value", "nested", "missing"])[
            0
        ].projected_properties
        == projected.properties
    )
    assert db_session.get(Entity, entity.id) is entity
    assert entity.properties == properties


@pytest.mark.parametrize("cleared", [False, True])
def test_projection_preserves_selected_protected_values(
    db_session, project, member, cleared, monkeypatch
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    entity = seed(
        db_session,
        project,
        {"requested": "visible", "restricted": "sensitive", "unrelated": "ignored"},
    )
    identifier = entity.id
    keys = define_dimension(db_session, project, "projection", ["staff"])
    for name in ("requested", "restricted", "absent"):
        _protect_property(db_session, keys, entity, name, "staff")
    with _as(project, member) as principal:
        if cleared:
            grant_principal(db_session, keys, principal, "staff")
        projected = read(db_session, project, [identifier], ["requested", "absent"])[0]
        original = render_entity(db_session, entity)["properties"]
        assert projected.properties == ({"requested": original["requested"]} if cleared else {})
        assert "unrelated" not in projected.properties and "restricted" not in projected.properties
        page = read_page(db_session, project, [identifier], ["requested", "absent"])
        assert page[0].projected_properties == projected.properties


@pytest.mark.parametrize("cleared", [False, True])
def test_projection_filters_hidden_records_before_loading(
    db_session, project, member, cleared, monkeypatch
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    entity = seed(db_session, project, {"requested": "secret"})
    identifier = entity.id
    keys = define_dimension(db_session, project, "projection-record", ["staff"])
    restrict_entity(db_session, keys, identifier, "staff")
    with _as(project, member) as principal:
        if cleared:
            grant_principal(db_session, keys, principal, "staff")
        actual = read(db_session, project, [identifier], ["requested"])
        assert [row.id for row in actual] == ([identifier] if cleared else [])
        assert [
            row.entity_id for row in read_page(db_session, project, [identifier], ["requested"])
        ] == ([identifier] if cleared else [])


def test_projection_preserves_order_and_scope(db_session, project, monkeypatch):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    first = seed(db_session, project, {"value": 1})
    second = seed(db_session, project, {"value": 2})
    ids = [second.id, uuid.uuid4(), first.id]
    assert [row.id for row in read(db_session, project, ids, ["value"])] == [second.id, first.id]
    assert (
        entity_projections_by_id(
            db_session, ids, project_id=uuid.uuid4(), tenant_id=project.tenant_id, fields=["value"]
        )
        == []
    )
    assert (
        entity_projections_by_id(
            db_session, ids, project_id=project.id, tenant_id=uuid.uuid4(), fields=["value"]
        )
        == []
    )
    assert read(db_session, project, [], ["value"]) == []
    page = read_page(db_session, project, [*ids, second.id], ["value"])
    assert len(page) == 2
    assert {row.entity_id for row in page} == {
        first.id,
        second.id,
    }
    wrong_project = SimpleNamespace(id=uuid.uuid4(), tenant_id=project.tenant_id)
    wrong_tenant = SimpleNamespace(id=project.id, tenant_id=uuid.uuid4())
    assert read_page(db_session, wrong_project, ids, ["value"]) == []
    assert read_page(db_session, wrong_tenant, ids, ["value"]) == []


def test_page_and_batch_projection_do_not_repeat_full_entity_loads(
    admin_client, db_session, project, monkeypatch
):
    from backend.api.ontology import entity_hydration

    entity = seed(db_session, project, {"value": 1, "unrelated": "not requested"})

    full_loads = []
    original = entity_hydration.entities_by_id

    def track_full_load(*args, **kwargs):
        full_loads.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(entity_hydration, "entities_by_id", track_full_load)

    original_projection = entity_hydration.entity_projections_by_id

    def unexpected_page_projection(*args, **kwargs):
        raise AssertionError("Projected pages must not fetch entity JSON twice")

    monkeypatch.setattr(entity_hydration, "entity_projections_by_id", unexpected_page_projection)
    page = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "entity_type": "record", "fields": ["value"]},
    )
    assert page.status_code == 200, page.text
    assert page.json()["items"][0]["properties"] == {"value": 1}
    assert full_loads == []
    monkeypatch.setattr(entity_hydration, "entity_projections_by_id", original_projection)
    batch = admin_client.post(
        "/api/ontology/entities/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(entity.id)], "fields": ["value"]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["items"][0]["properties"] == {"value": 1}
    # Visibility selects ids and projected hydration reads only the named fields.
    assert full_loads == []


@pytest.mark.parametrize("cleared", [False, True])
@pytest.mark.parametrize("inline", [False, True])
def test_page_rejoins_protected_values_once_at_rendering(
    db_session, project, member, cleared, inline, monkeypatch
):
    from backend.api.ontology import entity_page_compute
    from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
    from backend.modules.ontology import entity_visibility_page, read_model_entity_summaries
    from backend.modules.ontology.entity_visibility import EntityVisibility

    entity = seed(db_session, project, {"group": "a", "secret": "protected", "plain": "visible"})
    if inline:
        monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 0)
        monkeypatch.setattr(
            entity_page_compute, "_property_entity_scope", lambda *a, **k: [entity.id]
        )
    keys = define_dimension(db_session, project, "page-projection", ["staff"])
    _protect_property(db_session, keys, entity, "secret", "staff")
    query = PageQuery(
        entity_type="record",
        view="full",
        projected=("secret", "plain"),
        requested_limit=10,
        effective_limit=10,
    )
    original_page = EntityVisibility.page

    def previous_page(self, **kwargs):
        kwargs["defer_protected_values"] = False
        return original_page(self, **kwargs)

    with _as(project, member) as principal:
        if cleared:
            grant_principal(db_session, keys, principal, "staff")
        with monkeypatch.context() as old:
            old.setattr(EntityVisibility, "page", previous_page)
            expected, _ = compute_entity_page(
                db_session, query, project_id=project.id, tenant_id=project.tenant_id
            )

        def unexpected_overlay(*args, **kwargs):
            raise AssertionError("The final renderer must perform the protected-value read")

        monkeypatch.setattr(
            entity_visibility_page, "overlay_readable_projected_values", unexpected_overlay
        )
        monkeypatch.setattr(
            read_model_entity_summaries, "overlay_readable_projected_values", unexpected_overlay
        )
        actual, _ = compute_entity_page(
            db_session, query, project_id=project.id, tenant_id=project.tenant_id
        )
        assert actual == expected
        assert json.dumps(actual, default=str) == json.dumps(expected, default=str)
        assert actual["items"][0]["properties"] == (
            {"plain": "visible", "secret": "protected"} if cleared else {"plain": "visible"}
        )


def test_page_keeps_the_original_path_for_the_protected_context_summary(
    db_session, project, monkeypatch
):
    from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
    from backend.modules.ontology.entity_visibility import EntityVisibility

    seed(db_session, project, {"plain": "visible"})
    calls = []
    original_page = EntityVisibility.page

    def track_page(self, **kwargs):
        calls.append(kwargs["defer_protected_values"])
        return original_page(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", track_page)
    query = PageQuery(
        entity_type="record",
        view="full",
        projected=("__lodge_context_summary__",),
        requested_limit=10,
        effective_limit=10,
    )
    compute_entity_page(db_session, query, project_id=project.id, tenant_id=project.tenant_id)
    assert calls == [False]


def test_projected_properties_by_id_returns_requested_keys_only(db_session, project):
    properties = {"null_value": None, "kept": "x", "unrelated": "y" * 100}
    entity = seed(db_session, project, properties)
    other = seed(db_session, project, {"kept": "z"})

    projected = projected_properties_by_id(
        db_session,
        [entity.id, other.id],
        project_id=project.id,
        tenant_id=project.tenant_id,
        fields=["null_value", "kept", "missing"],
    )

    assert projected == {
        entity.id: {"null_value": None, "kept": "x"},
        other.id: {"kept": "z"},
    }


def test_projected_properties_by_id_ignores_other_projects_ids(db_session, project):
    entity = seed(db_session, project, {"kept": "x"})

    projected = projected_properties_by_id(
        db_session,
        [entity.id],
        project_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        fields=["kept"],
    )

    assert projected == {}


def test_projection_and_governed_sql_agree_on_record_visibility(db_session, project, member):
    plain = seed(db_session, project, {"kept": "x"})
    restricted = seed(db_session, project, {"kept": "y"})
    ids = [plain.id, restricted.id]
    keys = define_dimension(db_session, project, "projection-cohort", ["staff"])
    restrict_entity(db_session, keys, ids[1], "staff")
    with _as(project, member) as principal:
        for cleared in (False, True):
            if cleared:
                grant_principal(db_session, keys, principal, "staff")
            sql_ids = set(
                db_session.execute(
                    text("SELECT id FROM entities WHERE id=ANY(:ids)"), {"ids": ids}
                ).scalars()
            )
            assert {row.id for row in read(db_session, project, ids, ["kept"])} == sql_ids


def test_operation_projection_rejects_untrusted_aliases():
    with pytest.raises(ValueError, match="invalid id column"):
        operation_admitted_sql(
            kind=AssetKind.ENTITY,
            id_sql="e; DROP TABLE entities",
            candidate_ids_sql="SELECT id FROM entities",
            operation="aggregate",
            prefix="p",
        )
