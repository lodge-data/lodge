"""Source write-back through the API: mapping settings, a person's edit, and retries."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.core.connectors.writers import ConnectorWriteError
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def _seeded(world: World, *, settings: dict[str, Any] | None = None) -> Any:
    values = ["A1", "Tovin Hall", "Logged", "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(
        world.session, world.project, world.sheet_table, settings=settings
    )
    sheet_world.materialize(world, mapping)
    return mapping


def test_settings_default_to_refuse_and_round_trip(admin_client: TestClient, world: World) -> None:
    mapping = _seeded(world)
    url = f"/api/ontology/tabular/mappings/{mapping.id}/source-writeback"

    initial = admin_client.get(url)
    saved = admin_client.put(
        url,
        json={
            "conflict": "lodge_wins",
            # Retired: accepted from older clients and ignored.
            "unwritable": "refuse",
            "properties": {
                "stage": {
                    "sources": [{"datatable_id": str(world.sheet_table.id), "column": "stage"}],
                    "inverse_values": {"Scoped": "Work Scoped"},
                }
            },
        },
    )

    assert initial.status_code == 200, initial.text
    assert initial.json()["settings"]["conflict"] == "refuse"
    assert "unwritable" not in initial.json()["settings"]
    assert {"property": "stage", "column": "stage"} in initial.json()["properties"]
    assert "google_drive" in initial.json()["row_addressable_connector_types"]
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["conflict"] == "lodge_wins"
    assert admin_client.get(url).json()["settings"]["properties"]["stage"]["inverse_values"] == {
        "Scoped": "Work Scoped"
    }


@pytest.mark.parametrize(
    ("properties", "message"),
    [
        ({"height": {}}, "not a property this mapping maps"),
        ({"stage": {"sources": [{"datatable_id": "TABLE", "column": "missing"}]}}, "no column"),
    ],
)
def test_settings_naming_what_does_not_exist_are_refused(
    admin_client: TestClient, world: World, properties: dict[str, Any], message: str
) -> None:
    mapping = _seeded(world)
    raw = {
        name: {
            **item,
            "sources": [
                {**source, "datatable_id": str(world.sheet_table.id)}
                for source in item.get("sources", [])
            ],
        }
        for name, item in properties.items()
    }

    response = admin_client.put(
        f"/api/ontology/tabular/mappings/{mapping.id}/source-writeback",
        json={"properties": raw},
    )

    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_preview_names_the_cell_an_edit_would_write_and_sends_nothing(
    admin_client: TestClient, world: World
) -> None:
    mapping = _seeded(world)
    entity = sheet_world.site(world)

    response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/source-writeback/preview",
        json={"entity_id": str(entity.id), "property": "stage", "value": "Scheduled"},
    )

    assert response.status_code == 200, response.text
    source = response.json()["sources"][0]
    assert source["writable"] is True
    assert source["writes"][0]["locations"] == ["Pipeline / Pipeline, cell C3"]
    assert world.sheet.batches == []


def test_a_profile_edit_reports_its_write_back(admin_client: TestClient, world: World) -> None:
    _seeded(world)
    entity = sheet_world.site(world)

    response = admin_client.patch(
        f"/api/ontology/entities/{entity.id}/profile",
        json={"properties": {"notes": "injured"}, "corrects": ["notes"]},
    )

    assert response.status_code == 200, response.text
    assert [item["status"] for item in response.json()["source_writeback"]] == ["written"]
    assert world.sheet.cell(3, "notes") == "injured"


def test_a_profile_edit_of_a_changed_cell_is_a_conflict_with_both_values(
    admin_client: TestClient, world: World
) -> None:
    _seeded(world)
    entity = sheet_world.site(world)
    world.sheet.put(3, ["A1", "Tovin Hall", "Logged", "recovering"])

    response = admin_client.patch(
        f"/api/ontology/entities/{entity.id}/profile",
        json={"properties": {"notes": "injured"}, "corrects": ["notes"]},
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    outcome = detail["source_writeback"][0]
    assert outcome["status"] == "conflict_refused"
    assert outcome["source_current_values"] == ["recovering"]
    assert outcome["lodge_value"] == "injured"
    assert world.sheet.cell(3, "notes") == "recovering"
    # The failed request's transaction is discarded, as a request session is.
    world.session.rollback()
    assert sheet_world.site(world).properties["notes"] == "fast"


def test_an_edit_the_source_refuses_is_refused_and_changes_nothing(
    admin_client: TestClient, world: World
) -> None:
    _seeded(world)
    entity = sheet_world.site(world)
    world.sheet.refuse = ConnectorWriteError("Sign in again.", status_code=401)

    edited = admin_client.patch(
        f"/api/ontology/entities/{entity.id}/profile",
        json={"properties": {"notes": "injured"}, "corrects": ["notes"]},
    )

    assert edited.status_code == 409, edited.text
    [outcome] = edited.json()["detail"]["source_writeback"]
    assert (outcome["status"], outcome["message"]) == ("refused", "Sign in again.")
    assert world.sheet.cell(3, "notes") == "fast"


def test_an_edit_left_unwritten_before_refusals_is_retried_once(
    admin_client: TestClient, world: World
) -> None:
    from backend.models.tables.source_writebacks import STATUS_NOT_WRITTEN, SourceWriteback
    from backend.modules.ontology.entity_profiles.service import (
        update_entity_profile_overrides,
    )

    mapping = _seeded(world)
    entity = sheet_world.site(world)
    # Before every edit was written or refused, an unwritten edit stayed in
    # Lodge with a not_written record for someone to retry.
    update_entity_profile_overrides(
        world.session, entity, actor_id=None, authority="system", properties={"notes": "injured"}
    )
    legacy = SourceWriteback(
        project_id=world.project.id,
        tenant_id=world.project.tenant_id,
        mapping_id=mapping.id,
        entity_id=entity.id,
        property_name="notes",
        status=STATUS_NOT_WRITTEN,
    )
    world.session.add(legacy)
    world.session.commit()

    retried = admin_client.post(f"/api/ontology/tabular/source-writebacks/{legacy.id}/retry")

    assert retried.status_code == 200, retried.text
    assert [item["status"] for item in retried.json()["source_writeback"]] == ["written"]
    assert world.sheet.cell(3, "notes") == "injured"
    still_open = admin_client.get(
        f"/api/ontology/tabular/mappings/{mapping.id}/source-writebacks", params={"open_only": True}
    ).json()["items"]
    assert still_open == []
    repeated = admin_client.post(f"/api/ontology/tabular/source-writebacks/{legacy.id}/retry")
    assert repeated.status_code == 409
    assert repeated.json()["detail"] == "This edit is no longer awaiting retry."


def test_attempts_are_paged_and_isolated_by_branch(
    admin_client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api.tabular_ontology import source_writeback
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.tables.source_writebacks import STATUS_NOT_WRITTEN, SourceWriteback
    from backend.modules.ontology.source_writeback import ledger
    from backend.tests.api.branches.test_branch_entity_profile_writes import _branch

    mapping = _seeded(world)
    entity = sheet_world.site(world)
    monkeypatch.setattr(source_writeback, "LIST_LIMIT", 1)
    branch = _branch(world.session, world.project)
    attempts = [
        SourceWriteback(
            project_id=world.project.id,
            tenant_id=world.project.tenant_id,
            mapping_id=mapping.id,
            entity_id=entity.id,
            property_name="notes",
            status=STATUS_NOT_WRITTEN,
        )
        for _ in range(2)
    ]
    ids = [str(row.id) for row in attempts]
    world.session.add_all(attempts)
    world.session.commit()
    with selected_branch_scope(branch.id):
        other_id = ledger.record(
            ledger.Attempt(
                project_id=world.project.id,
                tenant_id=world.project.tenant_id,
                project_branch_id=branch.id,
                mapping_id=mapping.id,
                entity_id=entity.id,
                property_name="notes",
                operation_run_id=None,
                actor_id=None,
            ),
            status=STATUS_NOT_WRITTEN,
            reason="Branch edit",
            lodge_value="branch only",
        )
    url = f"/api/ontology/tabular/mappings/{mapping.id}/source-writeback"
    assert admin_client.get(url).json()["open_count"] == 2
    first = admin_client.get(url + "s?open_only=true").json()
    second = admin_client.get(url + "s?open_only=true&offset=1").json()
    assert first["has_more"] and not second["has_more"]
    assert {page["items"][0]["id"] for page in [first, second]} == set(ids)
    retry = admin_client.post(f"/api/ontology/tabular/source-writebacks/{other_id}/retry")
    assert retry.status_code == 404
    assert not world.sheet.batches
