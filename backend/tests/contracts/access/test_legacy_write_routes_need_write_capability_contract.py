"""Sacred contract: a legacy write route needs a capability that writes.

When opening a project stopped meaning "holds every viewer capability", each
route gated only by ``verify_project_access`` had to name its capability, and the
legacy write routes were first given their domain's READ capability. That kept
every built-in population, and let a narrow custom role write through a name
ending in ".read": a field rep role (``ontology.schema.read``,
``asset.write.content``, no ``asset.read.content``) could replace the ontology
schema and delete DataTables and reports.

Each such route now also requires the write capability of its area. The static
rule lives in ``test_mutations_are_not_read_gated``; these tests exercise the
call sites with real grants:

- the field rep gets a 404 from each schema, DataTable and report write;
- built-in editor and admin keep them, except the schema replacement, which is
  ``ontology.schema.write`` (govern, admin only) like every other schema edit;
- built-in viewer, the stored role of ordinary members, no longer reaches them.
  None of these routes has a frontend caller; the product UI already hides the
  equivalent actions from members without ``asset.write.content``, and a member
  who should change content is granted Editor on the Members page;
- saved views (collections) stay a member feature: anyone who can see the
  gallery saves and removes their own views, and changing another member's view
  needs ``asset.write.content``. The field rep's role holds that capability, so
  it may change shared views exactly as it may already tag, pin and archive
  assets; keeping a role out of shared views means not granting it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.tests.contracts.access.test_narrow_project_role_access_contract import (
    World,
    _as,
)

pytestmark = pytest.mark.contract

WRITERS = ("editor", "admin")


@pytest.fixture
def session_factory(db_session: Session):
    # Each request needs its own transaction lifecycle. A denied write must
    # not leave the next role using a closed transaction on the fixture session.
    connection = db_session.get_bind()
    return lambda: Session(bind=connection, join_transaction_mode="create_savepoint")


@pytest.fixture
def world(db_session: Session, project: Project, admin_user: User) -> World:
    return World(db_session, project, admin_user)


def _readers(world: World) -> dict[str, User]:
    """Callers that may read the project but must not use its legacy writes."""
    return {"field_rep": world.rep, "viewer": world.builtin["viewer"]}


def _table(world: World, name: str) -> DataTable:
    table = DataTable(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        display_name=name,
        # The DROP runs through the data-table name guard, so use its shape.
        pg_table_name=f"data_{world.project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "unit_cost", "type": "NUMERIC"}],
        row_count=0,
    )
    world.session.add(table)
    world.session.commit()
    return table


def test_only_a_schema_governor_replaces_the_ontology_schema(
    client: TestClient, world: World
) -> None:
    body = {"entity_types": [{"name": "account", "properties": ["region"]}]}
    path = f"/api/ontology/schema?project_id={world.project.id}"
    callers = {**_readers(world), "editor": world.builtin["editor"]}
    for label, user in callers.items():
        response = client.put(path, json=body, headers=_as(user))
        assert response.status_code == 404, (label, response.text)
    admin = client.put(path, json=body, headers=_as(world.builtin["admin"]))
    assert admin.status_code == 200, admin.text
    # Reading it stays open to every role that holds ontology.schema.read.
    read = client.get(path, headers=_as(world.rep))
    assert read.status_code == 200, read.text
    assert read.json()["entity_types"] == body["entity_types"]


def test_datatable_delete_and_branch_writes_need_write_capabilities(
    client: TestClient, world: World
) -> None:
    for label, user in _readers(world).items():
        deleted = client.delete(f"/api/tables/{world.table.id}", headers=_as(user))
        assert deleted.status_code == 404, (label, deleted.text)
        branched = client.post(
            f"/api/tables/{world.table.id}/branches",
            json={"name": f"try-{label}"},
            headers=_as(user),
        )
        assert branched.status_code == 404, (label, branched.text)

    for key in WRITERS:
        user = world.builtin[key]
        branched = client.post(
            f"/api/tables/{world.table.id}/branches",
            json={"name": f"scenario-{key}"},
            headers=_as(user),
        )
        assert branched.status_code == 201, (key, branched.text)
        branch_path = f"/api/tables/{world.table.id}/branches/{branched.json()['id']}"
        for label, reader in _readers(world).items():
            renamed = client.patch(branch_path, json={"name": label}, headers=_as(reader))
            assert renamed.status_code == 404, (label, renamed.text)
            archived = client.delete(branch_path, headers=_as(reader))
            assert archived.status_code == 404, (label, archived.text)
        archived = client.delete(branch_path, headers=_as(user))
        assert archived.status_code in (200, 204), (key, archived.text)
        for label, reader in _readers(world).items():
            restored = client.post(f"{branch_path}/unarchive", headers=_as(reader))
            assert restored.status_code == 404, (label, restored.text)
        restored = client.post(f"{branch_path}/unarchive", headers=_as(user))
        assert restored.status_code == 200, (key, restored.text)
        doomed = _table(world, f"scratch-{key}")
        deleted = client.delete(f"/api/tables/{doomed.id}", headers=_as(user))
        assert deleted.status_code == 204, (key, deleted.text)


def test_report_writes_need_asset_write_content(client: TestClient, world: World) -> None:
    base = f"/api/projects/{world.project.id}/reports"
    for label, user in _readers(world).items():
        created = client.post(base, json={"title": f"by {label}"}, headers=_as(user))
        assert created.status_code == 404, (label, created.text)

    created = {}
    for key in WRITERS:
        response = client.post(base, json={"title": f"by {key}"}, headers=_as(world.builtin[key]))
        assert response.status_code == 201, (key, response.text)
        created[key] = response.json()["id"]

    report = f"{base}/{created['editor']}"
    for label, user in _readers(world).items():
        updated = client.put(report, json={"title": "rewritten"}, headers=_as(user))
        assert updated.status_code == 404, (label, updated.text)
        deleted = client.delete(report, headers=_as(user))
        assert deleted.status_code == 404, (label, deleted.text)

    updated = client.put(report, json={"title": "revised"}, headers=_as(world.builtin["admin"]))
    assert updated.status_code == 200, updated.text
    deleted = client.delete(report, headers=_as(world.builtin["editor"]))
    assert deleted.status_code == 204, deleted.text


def test_saved_views_belong_to_their_creator(client: TestClient, world: World) -> None:
    base = f"/api/projects/{world.project.id}/collections"
    shared = client.post(
        base,
        json={"name": "Team view", "visibility": "project"},
        headers=_as(world.admin),
    )
    assert shared.status_code == 201, shared.text
    shared_path = f"{base}/{shared.json()['id']}"

    viewer = world.builtin["viewer"]
    # Another member's shared view is project content to a caller without
    # asset.write.content.
    renamed = client.patch(shared_path, json={"name": "viewer"}, headers=_as(viewer))
    assert renamed.status_code == 404, renamed.text
    archived = client.delete(shared_path, headers=_as(viewer))
    assert archived.status_code == 404, archived.text

    for label, user in _readers(world).items():
        # Their own view is theirs: the member UI saves and deletes views with
        # no write capability, and that keeps working.
        own = client.post(
            base, json={"name": f"Mine {label}", "visibility": "project"}, headers=_as(user)
        )
        assert own.status_code == 201, (label, own.text)
        own_path = f"{base}/{own.json()['id']}"
        renamed_own = client.patch(own_path, json={"name": f"Mine {label} 2"}, headers=_as(user))
        assert renamed_own.status_code == 200, (label, renamed_own.text)
        archived_own = client.delete(own_path, headers=_as(user))
        assert archived_own.status_code == 204, (label, archived_own.text)

    for label, user in (("field_rep", world.rep), ("editor", world.builtin["editor"])):
        renamed = client.patch(shared_path, json={"name": f"Team view {label}"}, headers=_as(user))
        assert renamed.status_code == 200, (label, renamed.text)
    archived = client.delete(shared_path, headers=_as(world.builtin["admin"]))
    assert archived.status_code == 204, archived.text


def test_purging_synced_content_needs_asset_write_content(
    client: TestClient, world: World, connector: ConnectorConfig
) -> None:
    purge = f"/api/connectors/{connector.id}/purge-data"
    viewer = world.builtin["viewer"]
    # Counting what a purge would remove is a read, and stays open to members.
    preview = client.post(purge, json={"dry_run": True}, headers=_as(viewer))
    assert preview.status_code == 200, preview.text
    # The field rep holds no connector.read and never reaches the connector.
    for label, user in _readers(world).items():
        response = client.post(purge, headers=_as(user))
        assert response.status_code == 404, (label, response.text)
    purged = client.post(purge, headers=_as(world.builtin["editor"]))
    assert purged.status_code == 200, purged.text


def test_network_mapping_writes_need_asset_write_content(client: TestClient, world: World) -> None:
    nodes = _table(world, "people")
    edges = _table(world, "links")
    mapping = NetworkMapping(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        display_name="team",
        node_table_id=nodes.id,
        edge_table_id=edges.id,
        node_id_col="unit_cost",
        node_label_col="unit_cost",
        edge_source_col="unit_cost",
        edge_target_col="unit_cost",
    )
    world.session.add(mapping)
    world.session.commit()
    path = f"/api/network/mappings/{mapping.id}"

    for label, user in _readers(world).items():
        renamed = client.patch(path, json={"display_name": label}, headers=_as(user))
        assert renamed.status_code == 404, (label, renamed.text)
        deleted = client.delete(path, headers=_as(user))
        assert deleted.status_code == 404, (label, deleted.text)
    editor = _as(world.builtin["editor"])
    renamed = client.patch(path, json={"display_name": "team 2"}, headers=editor)
    assert renamed.status_code == 200, renamed.text
    deleted = client.delete(path, headers=editor)
    assert deleted.status_code == 204, deleted.text
