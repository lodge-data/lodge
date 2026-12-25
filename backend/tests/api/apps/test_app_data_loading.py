"""Usage loads without project-wide source work; drilldowns keep governance."""

from __future__ import annotations

import pytest

from backend.tests.api.apps.test_app_data import Lineage, _member, _publish, _types
from backend.tests.api.apps.test_public_app_source_projects import World, world
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration
__all__ = ["world"]


def _get(world: World, query: str, headers=None):
    return world.client.get(
        f"/api/app-workspaces/{world.workspace['id']}/data?{query}",
        headers=headers or world.headers,
    )


def test_usage_skips_alerts_lineage_and_freshness(world: World, monkeypatch):
    Lineage(world)
    _publish(world)

    def forbidden(*args, **kwargs):
        raise AssertionError("usage must not compute source details")

    monkeypatch.setattr("backend.api.public_apps.app_data.viewer_attention_items", forbidden)
    monkeypatch.setattr("backend.modules.public_apps.app_data.report.project_lineage", forbidden)
    monkeypatch.setattr("backend.modules.public_apps.app_data.report._freshness", forbidden)
    response = _get(world, "include_sources=false")
    assert response.status_code == 200, response.text
    home = _types(response.json(), "app")
    assert set(home) == {"person", "coach", "plays_for"}
    assert home["person"]["properties"][0]["name"] == "given_name"
    assert all(not item["sources"] and not item["alerts"] for item in home.values())


def test_drilldown_loads_only_the_requested_type(world: World):
    lineage = Lineage(world)
    _publish(world)
    response = _get(world, "source_type=person")
    assert response.status_code == 200, response.text
    home = _types(response.json(), "app")
    assert home["person"]["sources"][0]["mapping_id"] == str(lineage.person_mapping.id)
    assert not home["coach"]["sources"]
    assert not home["plays_for"]["sources"]
    assert "Payroll" not in response.text


@pytest.mark.parametrize(
    "query",
    ["include_sources=false", "source_type=person", "source_type=person&include_lineage=false"],
)
def test_progressive_reads_still_require_admin(world: World, query):
    Lineage(world)
    _publish(world)
    headers = _member(world, "viewer")
    headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    assert _get(world, query, headers).status_code == 404


def test_direct_sources_skip_upstream_history_alert_scans_and_freshness(world: World, monkeypatch):
    lineage = Lineage(world)
    _publish(world)

    def forbidden(*args, **kwargs):
        raise AssertionError("direct source reads must not compute upstream history")

    monkeypatch.setattr("backend.api.public_apps.app_data.viewer_attention_items", forbidden)
    monkeypatch.setattr("backend.modules.public_apps.app_data.lineage._walk", forbidden)
    monkeypatch.setattr("backend.modules.public_apps.app_data.report._freshness", forbidden)
    response = _get(world, "source_type=person&include_lineage=false")
    assert response.status_code == 200, response.text
    assert response.json()["lineage_included"] is False
    [source] = _types(response.json(), "app")["person"]["sources"]
    assert source["mapping_id"] == str(lineage.person_mapping.id)
    assert source["table"]["name"] == "Players tab"
    assert source["refreshed_at"].startswith("2026-11-12T09:30")
    assert source["origins"] == []
    assert "Payroll" not in response.text


def test_history_traces_only_the_requested_readable_mapping(world: World):
    lineage = Lineage(world)
    _publish(world)
    # A second active mapping fills the same type, so filtering must happen
    # before the walk rather than simply hiding its result in the browser.
    other = lineage.coach_mapping
    other.mapping_config = {**other.mapping_config, "entity_type": "person"}
    world.session.add(other)
    world.session.commit()
    response = _get(world, f"source_type=person&source_mapping_id={lineage.person_mapping.id}")
    assert response.status_code == 200, response.text
    assert response.json()["lineage_included"] is True
    [source] = _types(response.json(), "app")["person"]["sources"]
    assert source["mapping_id"] == str(lineage.person_mapping.id)
    assert source["origins"]
    assert "Payroll" not in response.text


def test_mapping_selector_does_not_turn_restricted_mappings_into_an_id_oracle(
    world: World, monkeypatch
):
    import uuid

    from backend.modules.assets import AssetKind
    from backend.modules.public_apps.app_data import lineage as module

    lineage = Lineage(world)
    _publish(world)
    original = module.hidden_ids

    def hidden(session, project_id, kind, ids):
        result = original(session, project_id, kind, ids)
        if kind == AssetKind.TABULAR_ONTOLOGY_MAPPING:
            return result | ({lineage.person_mapping.id} & set(ids))
        return result

    monkeypatch.setattr(module, "hidden_ids", hidden)
    for mapping_id in (lineage.person_mapping.id, uuid.uuid4()):
        response = _get(
            world, f"source_type=person&include_lineage=false&source_mapping_id={mapping_id}"
        )
        assert response.status_code == 200, response.text
        person = _types(response.json(), "app")["person"]
        assert person["sources"] == []
        assert person["withheld_sources"] == 1
        assert lineage.person_mapping.name not in response.text


def test_only_list_reads_count_records(world: World, monkeypatch):
    """Counts serve the type list; drilldowns and the direct-source read skip them."""
    Lineage(world)
    _publish(world)
    calls: list[set[str] | None] = []
    from backend.modules.public_apps.app_data import report

    real = report.active_entity_counts_by_type

    def counted(*args, **kwargs):
        calls.append(kwargs.get("entity_types"))
        return real(*args, **kwargs)

    monkeypatch.setattr(report, "active_entity_counts_by_type", counted)
    usage = _get(world, "include_sources=false").json()
    assert _types(usage, "app")["person"]["record_count"] is not None
    # Only the types the app uses are counted.
    assert calls and all(c is not None and "never_read" not in c for c in calls)
    calls.clear()
    for query in ("include_lineage=false", "source_type=person"):
        body = _get(world, query).json()
        assert _types(body, "app")["person"]["record_count"] is None
    assert calls == []
