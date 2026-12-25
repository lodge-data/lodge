"""The app data page: the ontology an app reads, and where each piece comes from.

The app's code (its published bundle and its App Workspace source) and its
visitors' recorded reads decide which types and properties it uses. Each used
type is traced through its active mappings to their tables, and above them to
the connector, Lodge sheet, transforms and tables that feed them, with the last
refresh and the open layout, freshness and failure alerts. Only project admins
read the page, and nothing the admin cannot read is named.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.transforms.storage import Transform
from backend.models.workspaces.app_type_reads import PublicAppTypeRead
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.permissions.members import add_member
from backend.modules.public_apps.app_data import lineage as lineage_module
from backend.modules.public_apps.type_reads import reset_throttle
from backend.tests.api.access.oauth_mcp_support import make_user, session_headers
from backend.tests.api.apps.test_public_app_source_projects import World, world
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

__all__ = ["world"]

_BUNDLE = """
export default function App(lodge) {
  lodge.listEntities({ entityType: "person", fields: ["given_name", "not_declared"] });
  lodge.listEntities({ entityType: "coach", orderBy: "hired_on:desc" });
  lodge.traverseRelationships({ relationshipTypes: ["plays_for"] });
  lodge.listEntities({ entityType: "ghost_type" });
  return "roster";
}
"""
_SOURCE = {"src/team.ts": 'export const team = () => sdk.listEntities({entityType: "team"});\n'}
_LAST_SYNC = datetime(2026, 11, 10, 8, 0, tzinfo=timezone.utc)
_REFRESHED = datetime(2026, 11, 12, 9, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


@pytest.fixture(autouse=True)
def _fresh_throttle() -> None:
    reset_throttle()


def _scoped(project: Project) -> dict[str, Any]:
    return {"tenant_id": project.tenant_id, "project_id": project.id}


def _table(session: Session, project: Project, name: str, columns: list[str], **extra) -> DataTable:
    table = DataTable(
        **_scoped(project),
        display_name=name,
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=12,
        **extra,
    )
    session.add(table)
    session.flush()
    return table


def _mapping(
    session: Session, table: DataTable, config: dict[str, Any], *, pinned: bool = True
) -> TabularOntologyMapping:
    fingerprint = schema_fingerprint(table) if pinned else "an-older-layout"
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{config['entity_type'].title()} mapping",
        schema_fingerprint=fingerprint,
        mapping_config={
            "aggregation": "row_per_entity",
            "property_mappings": [],
            "relationship_mappings": [],
            "allow_no_property_mappings": True,
            **config,
            "schema_fingerprint": fingerprint,
        },
    )
    session.add(mapping)
    session.flush()
    return mapping


def _edge(session: Session, project: Project, up: tuple[str, uuid.UUID], down: DataTable) -> None:
    session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=up[0],
            upstream_id=up[1],
            downstream_kind="datatable",
            downstream_id=down.id,
            edge_type="derived_from",
        )
    )


class Lineage:
    """Home's ontology and the chain of sources that fills it."""

    def __init__(self, world: World) -> None:
        session, home = world.session, world.home
        scoped = _scoped(home)
        session.add(
            EntityTypeDefinition(
                **scoped,
                name="person",
                display_name="Player",
                properties=[
                    {"name": "given_name", "display_name": "Given name", "type": "string"},
                    {"name": "team_name", "display_name": "Team", "type": "string"},
                    {"name": "salary", "display_name": "Salary", "type": "number"},
                ],
            )
        )
        session.add(EntityTypeDefinition(**scoped, name="coach", display_name="Coach"))
        session.add(EntityTypeDefinition(**scoped, name="never_read", display_name="Unused"))
        session.add(
            RelationshipTypeDefinition(
                **scoped,
                name="plays_for",
                display_name="Plays for",
                from_entity_type="person",
                to_entity_type="team",
                cardinality="many_to_one",
            )
        )
        session.add(EntityTypeDefinition(**_scoped(world.source), name="team", display_name="Team"))
        self.connector = ConnectorConfig(
            **scoped,
            connector_type="google_drive",
            display_name="Roster spreadsheet",
            credentials_encrypted="fixture",
            status="active",
            config_json={},
            last_sync_at=_LAST_SYNC,
        )
        session.add(self.connector)
        session.flush()
        self.players = _table(
            session,
            home,
            "Players tab",
            ["player_id", "given_name", "team"],
            connector_config_id=self.connector.id,
            source_path="Roster/Players",
        )
        self.raw = _table(session, home, "Raw roster export", ["player_id"])
        self.transform = Transform(**scoped, display_name="Clean roster", kind="python")
        session.add(self.transform)
        # A table of a project the reader of this page may not read feeds it too.
        self.foreign = _table(session, world.other, "Payroll", ["player_id", "salary"])
        self.sheet = SpreadsheetWorkspace(
            **scoped,
            name="Roster edits",
            state_json={"sheetOrder": [], "sheets": {}},
            data_source_kind="datatable",
            data_source_id=self.players.id,
        )
        session.add(self.sheet)
        session.flush()
        for upstream in (
            ("datatable", self.raw.id),
            ("transform", self.transform.id),
            ("datatable", self.foreign.id),
        ):
            _edge(session, home, upstream, self.players)
        self.person_mapping = _mapping(
            session,
            self.players,
            {
                "entity_type": "person",
                "identity_columns": ["player_id"],
                "name_column": "given_name",
                "relationship_mappings": [
                    {
                        "relationship_type": "plays_for",
                        "column": "team",
                        "target_entity_types": ["team"],
                    }
                ],
            },
        )
        session.add(
            TabularOntologyMaterializationRun(
                **scoped,
                datatable_id=self.players.id,
                mapping_id=self.person_mapping.id,
                schema_fingerprint=self.person_mapping.schema_fingerprint,
                status="completed",
                started_at=_REFRESHED - timedelta(minutes=5),
                completed_at=_REFRESHED,
            )
        )
        # The raw export changed after the players table last read it: stale.
        for kind, asset_id, at in (
            ("datatable", self.players.id, _REFRESHED),
            ("datatable", self.raw.id, _REFRESHED + timedelta(hours=1)),
        ):
            session.add(
                AssetMaterialization(
                    tenant_id=home.tenant_id, asset_kind=kind, asset_id=asset_id, emitted_at=at
                )
            )
        # The coaches sheet lost the column its mapping reads: a layout break.
        self.coaches = _table(session, home, "Coaches tab", ["name"])
        self.coach_mapping = _mapping(
            session,
            self.coaches,
            {"entity_type": "coach", "identity_columns": ["coach_id"], "name_column": "name"},
            pinned=False,
        )
        session.commit()


def _write_source(world: World) -> dict[str, Any]:
    patched = world.client.patch(
        f"/api/app-workspaces/{world.workspace['id']}",
        json={"expected_revision": world.workspace["revision"], "files_upsert": _SOURCE},
        headers=world.headers,
    )
    assert patched.status_code == 200, patched.text
    world.workspace = patched.json()
    return world.workspace


def _publish(world: World) -> dict[str, Any]:
    _write_source(world)
    body = {
        "revision": world.workspace["revision"],
        "javascript": _BUNDLE,
        "css": "",
        "theme": {"mode": "light", "tone": "neutral", "tokens": {"--background": "oklch(1 0 0)"}},
        "source_project_ids": [str(world.source.id)],
    }
    published = world.client.post(world.publication_url, json=body, headers=world.headers)
    assert published.status_code == 200, published.text
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    return published.json()["publication"]


def _data(world: World, headers: dict[str, str] | None = None) -> Any:
    return world.client.get(
        f"/api/app-workspaces/{world.workspace['id']}/data", headers=headers or world.headers
    )


def _types(body: dict[str, Any], role: str) -> dict[str, dict[str, Any]]:
    project = next(p for p in body["projects"] if p["role"] == role)
    return {t["name"]: t for t in project["types"]}


def _member(world: World, role: str) -> dict[str, str]:
    person = make_user(world.session)
    add_member(world.session, project_id=world.home.id, user_id=person.id, role=role)
    world.session.commit()
    return {**session_headers(person), "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}


def test_the_page_lists_what_the_code_names_and_where_each_type_comes_from(
    world: World,
) -> None:
    lineage = Lineage(world)
    publication = _publish(world)

    response = _data(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == publication["revision"]
    assert body["bundle_scanned"] is True

    home = _types(body, "app")
    # Code names person, coach and plays_for; never_read is defined but unused.
    assert set(home) == {"person", "coach", "plays_for"}
    person = home["person"]
    assert (person["display_name"], person["in_code"]) == ("Player", True)
    # Properties: the declared ones the code names. An undeclared name is not a property.
    assert [p["name"] for p in person["properties"]] == ["given_name"]

    [source] = person["sources"]
    assert source["mapping_id"] == str(lineage.person_mapping.id)
    assert source["refreshed_at"].startswith("2026-11-12T09:30")
    assert source["table"]["name"] == "Players tab"
    assert source["table"]["source_path"] == "Roster/Players"
    origins = {(o["kind"], o["name"]): o for o in source["origins"]}
    assert set(origins) == {
        ("connector", "Roster spreadsheet"),
        ("spreadsheet_workspace", "Roster edits"),
        ("datatable", "Raw roster export"),
        ("transform", "Clean roster"),
    }
    assert origins[("connector", "Roster spreadsheet")]["refreshed_at"].startswith(
        "2026-11-10T08:00"
    )
    # The other project's payroll table feeds it, but is never named.
    assert source["withheld_origins"] == 1
    assert source["updating_origins"] == 0
    assert "Payroll" not in response.text
    assert [a["kind"] for a in person["alerts"]] == ["freshness"]

    # The relationship comes from the same mapping.
    assert [s["mapping_id"] for s in home["plays_for"]["sources"]] == [
        str(lineage.person_mapping.id)
    ]
    coach_alerts = home["coach"]["alerts"]
    assert [a["kind"] for a in coach_alerts] == ["layout"]
    assert "no longer fits" in coach_alerts[0]["reason"]

    # The source project's type is named in the workspace source.
    assert set(_types(body, "source")) == {"team"}
    assert body["unmatched"] == [{"kind": "entity_type", "name": "ghost_type"}]


def test_visitor_reads_are_recorded_and_listed_with_the_properties_they_read(
    world: World, visitor: TestClient, db_session: Session
) -> None:
    Lineage(world)
    publication = _publish(world)
    token = publication["token"]
    for _ in range(3):
        page = visitor.get(
            f"/api/public-apps/{token}/ontology/entities/page",
            params={"view": "summary", "limit": 5, "entity_type": "person", "fields": "team_name"},
        )
        assert page.status_code == 200, page.text

    rows = db_session.scalars(
        select(PublicAppTypeRead).where(
            PublicAppTypeRead.publication_id == uuid.UUID(publication["id"])
        )
    ).all()
    recorded = {(r.kind, r.type_name, r.property_name) for r in rows}
    assert ("entity_type", "person", "") in recorded
    assert ("entity_type", "person", "team_name") in recorded
    # Three reads of the same names write each row once.
    assert len(rows) == len(recorded)

    person = _types(_data(world).json(), "app")["person"]
    assert person["last_read_at"] is not None
    team_name = next(p for p in person["properties"] if p["name"] == "team_name")
    assert (team_name["in_code"], team_name["last_read_at"] is not None) == (False, True)


def test_names_a_visitor_makes_up_are_never_listed(
    world: World, visitor: TestClient, db_session: Session
) -> None:
    Lineage(world)
    token = _publish(world)["token"]
    page = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/page",
        params={"view": "summary", "limit": 5, "entity_type": "made_up", "fields": "pretend"},
    )
    assert page.status_code == 200, page.text
    page = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/page",
        params={"view": "summary", "limit": 5, "entity_type": "person", "fields": "pretend"},
    )
    assert page.status_code == 200, page.text

    types = _types(_data(world).json(), "app")
    assert "made_up" not in types
    assert "pretend" not in {p["name"] for p in types["person"]["properties"]}


def test_a_full_publication_refreshes_only_the_reads_it_holds(
    world: World, visitor: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    Lineage(world)
    publication = _publish(world)
    token = publication["token"]

    def read(entity_type: str) -> None:
        page = visitor.get(
            f"/api/public-apps/{token}/ontology/entities/page",
            params={"view": "summary", "limit": 5, "entity_type": entity_type},
        )
        assert page.status_code == 200, page.text

    def stored() -> dict[str, datetime]:
        rows = db_session.scalars(
            select(PublicAppTypeRead).where(
                PublicAppTypeRead.publication_id == uuid.UUID(publication["id"])
            )
        ).all()
        db_session.expire_all()
        return {row.type_name: row.last_read_at for row in rows}

    read("person")
    first = stored()["person"]
    monkeypatch.setattr("backend.modules.public_apps.type_reads.MAX_ROWS_PER_PUBLICATION", 1)
    reset_throttle()
    read("person")
    read("coach")

    after = stored()
    assert set(after) == {"person"}
    assert after["person"] >= first


def test_a_project_admin_reads_the_page_and_others_are_refused(world: World) -> None:
    Lineage(world)
    _publish(world)
    for role in ("viewer", "editor"):
        refused = _data(world, _member(world, role))
        assert refused.status_code == 404, refused.text

    admin = _data(world, _member(world, "admin"))
    assert admin.status_code == 200, admin.text
    body = admin.json()
    # The admin of the app's project does not read the source project: it is listed, unnamed.
    [source] = [p for p in body["projects"] if p["role"] == "source"]
    assert (source["name"], source["readable"], source["types"]) == (None, False, [])
    assert str(world.source.id) == source["project_id"]
    assert "team" not in {t["name"] for p in body["projects"] for t in p["types"]}


def test_an_unpublished_app_reads_its_workspace_source_only(world: World) -> None:
    Lineage(world)
    response = _data(world)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["revision"], body["bundle_scanned"]) == (None, False)
    assert [p["role"] for p in body["projects"]] == ["app"]
    # No workspace source yet and no bundle: nothing is in use.
    assert body["projects"][0]["types"] == []


def test_an_unknown_workspace_is_not_found(world: World) -> None:
    response = world.client.get(f"/api/app-workspaces/{uuid.uuid4()}/data", headers=world.headers)
    assert response.status_code == 404


def test_each_type_carries_its_look_count_link_ends_and_step_links(world: World) -> None:
    """The page explains a type in the ontology's own words and draws the real chain."""
    from backend.models.knowledge.entities import Entity

    lineage = Lineage(world)
    session, home = world.session, world.home
    person = session.exec(
        select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == home.id, EntityTypeDefinition.name == "person"
        )
    ).one()
    person.description = "Someone on the roster"
    person.icon = "user"
    person.color = "#2563eb"
    now = datetime.now(timezone.utc)
    for name in ("Ada", "Grace"):
        session.add(
            Entity(
                tenant_id=home.tenant_id,
                project_id=home.id,
                entity_type="person",
                canonical_name=name,
                aliases=[],
                properties={},
                mention_count=1,
                source_documents=[],
                created_at=now,
                updated_at=now,
            )
        )
    session.commit()
    _publish(world)

    usage = _types(
        world.client.get(
            f"/api/app-workspaces/{world.workspace['id']}/data?include_sources=false",
            headers=world.headers,
        ).json(),
        "app",
    )
    player = usage["person"]
    assert (player["description"], player["icon"], player["color"]) == (
        "Someone on the roster",
        "user",
        "#2563eb",
    )
    stored = session.exec(
        select(Entity).where(
            Entity.project_id == home.id,
            Entity.entity_type == "person",
            Entity.archived_at.is_(None),  # type: ignore[union-attr]
        )
    ).all()
    assert len(stored) >= 2
    assert player["record_count"] == len(stored)
    assert usage["coach"]["record_count"] == 0
    assert (player["link_from"], player["link_to"]) == (None, None)

    plays_for = usage["plays_for"]
    assert plays_for["record_count"] is None
    assert plays_for["link_from"] == {
        "name": "person",
        "display_name": "Player",
        "icon": "user",
        "color": "#2563eb",
    }
    # Team is defined in the source project: named, without a look of its own here.
    assert plays_for["link_to"]["name"] == "team"

    response = _data(world)
    [source] = _types(response.json(), "app")["person"]["sources"]
    origins = {o["name"]: o for o in source["origins"]}
    players = str(lineage.players.id)
    assert origins["Roster spreadsheet"]["connector_type"] == "google_drive"
    assert origins["Roster spreadsheet"]["feeds"] == [players]
    assert origins["Raw roster export"]["feeds"] == [players]
    assert origins["Clean roster"]["connector_type"] is None
    assert all(o["depth"] == 1 for o in origins.values())


@pytest.mark.parametrize("held", [True, False])
def test_a_hidden_table_says_whether_its_access_is_being_re_checked(
    world: World, monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    lineage = Lineage(world)
    _publish(world)
    players = lineage.players.id
    hidden_ids = lineage_module.hidden_ids

    def hide_players(session, project_id, kind, ids, *args, **kwargs):
        hidden = hidden_ids(session, project_id, kind, ids, *args, **kwargs)
        return hidden | {players} if kind == AssetKind.DATATABLE and players in ids else hidden

    def held_tables(session, kind, ids):
        return {players} if held and kind == AssetKind.DATATABLE and players in set(ids) else set()

    monkeypatch.setattr(lineage_module, "hidden_ids", hide_players)
    monkeypatch.setattr(lineage_module, "held_ids", held_tables)

    response = _data(world)
    assert response.status_code == 200, response.text
    [source] = _types(response.json(), "app")["person"]["sources"]
    assert source["table"] is None
    assert source["table_access_updating"] is held
    assert "Players tab" not in response.text


def test_a_readable_table_is_never_flagged_as_re_checking(world: World) -> None:
    Lineage(world)
    _publish(world)
    [source] = _types(_data(world).json(), "app")["person"]["sources"]
    assert source["table"]["name"] == "Players tab"
    assert source["table_access_updating"] is False


def test_a_held_upstream_source_is_counted_apart_from_restricted_ones(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    lineage = Lineage(world)
    _publish(world)
    payroll = lineage.foreign.id

    def held_payroll(session, kind, ids):
        return {payroll} if kind == AssetKind.DATATABLE and payroll in set(ids) else set()

    monkeypatch.setattr(lineage_module, "held_ids", held_payroll)

    response = _data(world)
    assert response.status_code == 200, response.text
    [source] = _types(response.json(), "app")["person"]["sources"]
    # Payroll is hidden only by its hold: counted as updating, never named.
    assert (source["withheld_origins"], source["updating_origins"]) == (0, 1)
    assert "Payroll" not in response.text


def test_app_data_works_on_a_branch_using_branch_code_and_ontology(world: World) -> None:
    from backend.models.project_branches import ProjectBranch

    Lineage(world)
    _publish(world)
    branch = ProjectBranch(
        tenant_id=world.home.tenant_id,
        project_id=world.home.id,
        name="Draft edits",
        clock_at=datetime.now(timezone.utc),
    )
    world.session.add(branch)
    world.session.commit()

    response = world.client.get(
        f"/api/app-workspaces/{world.workspace['id']}/data",
        headers={**world.headers, "X-Lodge-Branch-Id": str(branch.id)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] is None
    assert body["first_recorded_at"] is None
    assert "team" in _types(body, "source")
