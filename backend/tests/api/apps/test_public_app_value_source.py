"""A published app's value menu shows each source only as far as its viewer may see.

One record, ``Jordan Reyes``, takes its ``school`` from two tables: an open
roster and a payroll table only ``staff`` may read. The roster's
``scout_note`` column and the record's ``salary`` property may be shown only
to ``staff`` too. The lineage runs roster export -> roster -> record and
payroll -> record. A guest without ``staff`` must get the roster row (less
the note) and the roster chain, with nothing about payroll; a member holding
``staff`` gets everything.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN, create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.permissions import add_member
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _sign_in,
)
from backend.tests.api.access.test_public_app_guests import mailbox as mailbox
from backend.tests.api.access.test_public_app_organization_access import _credential, _member
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PAYROLL_SENTINEL = "Payroll ledger sentinel"
NOTE_SENTINEL = "Scout note sentinel"
SALARY_SENTINEL = 918273


@pytest.fixture(autouse=True)
def _tables_in_committed_sessions(engine, project: Project, monkeypatch) -> None:
    """Table writes meter through their own committed sessions, as in production."""
    with Session(engine) as session:
        if session.get(Tenant, project.tenant_id) is None:
            session.add(Tenant(id=project.tenant_id, name="Value source", slug="value-source"))
            session.commit()
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(settings, "iceberg_enabled", False)


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


@dataclass
class World:
    link: str
    keys: AthleteKeys
    workspace: dict
    record: uuid.UUID
    roster: uuid.UUID
    roster_export: uuid.UUID
    payroll: uuid.UUID


def _table(
    session: Session, project: Project, name: str, frame: pd.DataFrame
) -> tuple[DataTable, str]:
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name=name,
        df=frame,
        source_filename=f"{name.lower().replace(' ', '_')}.csv",
    )
    row_key = read_rows(session, table, include_internal_columns=True).rows[0][
        INTERNAL_ROW_ID_COLUMN
    ]
    return table, str(row_key)


def _provenance(
    session: Session,
    project: Project,
    record: Entity,
    property_name: str,
    value: object,
    table: DataTable,
    row_key: str,
) -> None:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        trigger_kind="test",
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
    )
    record_entity_property_provenance(
        session,
        project_id=project.id,
        entity_id=record.id,
        property_name=property_name,
        value=value,
        source_kind=AssetKind.DATATABLE,
        source_id=table.id,
        source_locator={"row_key": row_key, "columns": [property_name]},
        source_columns=[property_name],
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=envelope,
    )


def _edge(
    session: Session, upstream: tuple[AssetKind, uuid.UUID], downstream: tuple[AssetKind, uuid.UUID]
) -> None:
    record_edge(
        session,
        upstream_kind=upstream[0],
        upstream_id=upstream[1],
        downstream_kind=downstream[0],
        downstream_id=downstream[1],
        edge_type="derived_from",
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )


@pytest.fixture
def world(publisher: TestClient, db_session: Session, project: Project) -> World:
    record = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jordan Reyes",
        properties={"school": "Central High", "salary": SALARY_SENTINEL},
        mention_count=1,
    )
    db_session.add(record)
    db_session.flush()
    roster_export, _ = _table(
        db_session, project, "Roster export", pd.DataFrame({"name": ["Jordan Reyes"]})
    )
    roster, roster_row = _table(
        db_session,
        project,
        "Roster",
        pd.DataFrame(
            {"name": ["Jordan Reyes"], "school": ["Central High"], "scout_note": [NOTE_SENTINEL]}
        ),
    )
    payroll, payroll_row = _table(
        db_session,
        project,
        PAYROLL_SENTINEL,
        pd.DataFrame({"name": ["Jordan Reyes"], "school": ["Central High"]}),
    )
    _provenance(db_session, project, record, "school", "Central High", roster, roster_row)
    _provenance(db_session, project, record, "school", "Central High", payroll, payroll_row)
    entity = (AssetKind.ENTITY, record.id)
    _edge(db_session, (AssetKind.DATATABLE, roster_export.id), (AssetKind.DATATABLE, roster.id))
    _edge(db_session, (AssetKind.DATATABLE, roster.id), entity)
    _edge(db_session, (AssetKind.DATATABLE, payroll.id), entity)
    ids = World(
        link="",
        keys=define_dimension(db_session, project, "office", ["staff"]),
        workspace={},
        record=record.id,
        roster=roster.id,
        roster_export=roster_export.id,
        payroll=payroll.id,
    )
    restrict_record(db_session, ids.keys, "data_tables", payroll.id, "staff")
    restrict_operation(
        db_session, ids.keys, "datatable", roster.id, "embed", "staff", property_name="scout_note"
    )
    restrict_operation(
        db_session, ids.keys, "entity", record.id, "embed", "staff", property_name="salary"
    )
    db_session.commit()
    ids.workspace, ids.link = _guest_link_app(publisher, project, db_session)
    return ids


def _guest(
    publisher: TestClient, visitor: TestClient, mailbox: _Mailbox, world: World
) -> dict[str, str]:
    _invite(publisher, world.workspace, "guest@example.com")
    return _sign_in(visitor, mailbox, world.link, "guest@example.com")


def _staff_member(
    publisher: TestClient, db_session: Session, project: Project, world: World
) -> dict[str, str]:
    user = _member(db_session)
    add_member(db_session, project_id=project.id, user_id=user.id, role="viewer")
    grant_principal(db_session, world.keys, AccessPrincipal("user", str(user.id)), "staff")
    db_session.commit()
    return _credential(publisher, user, world.link, host="testserver")


def _value_source(visitor: TestClient, world: World, headers: dict[str, str], **params: str):
    return visitor.get(
        f"/api/public-apps/{world.link}/value-source",
        params={"entity_id": str(world.record), **params},
        headers=headers,
    )


def test_a_guest_sees_the_open_source_and_chain_and_nothing_of_what_is_withheld(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    world: World,
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)

    response = _value_source(visitor, world, headers, property_name="school")

    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body["name"] == "Jordan Reyes"
    assert body["withheld"] is True
    [source] = body["sources"]
    assert (source["name"], source["id"]) == ("Roster", str(world.roster))
    assert source["row"]["number"] == 1
    assert source["row"]["cells"] == {"name": "Jordan Reyes", "school": "Central High"}
    assert source["row"]["columns"] == ["school"]
    steps = {(step["name"], step["depth"]) for step in body["lineage"]}
    assert steps == {("Roster", 1), ("Roster export", 2)}
    # The payroll table, its row and its lineage step leave no trace at all.
    for withheld in (str(world.payroll), PAYROLL_SENTINEL, NOTE_SENTINEL, "scout_note"):
        assert withheld not in response.text


def test_a_member_with_access_sees_the_full_chain(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    world: World,
) -> None:
    headers = _staff_member(publisher, db_session, project, world)

    response = _value_source(visitor, world, headers, property_name="school")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["withheld"] is False
    by_name = {source["name"]: source for source in body["sources"]}
    assert set(by_name) == {"Roster", PAYROLL_SENTINEL}
    assert by_name["Roster"]["row"]["cells"]["scout_note"] == NOTE_SENTINEL
    assert by_name[PAYROLL_SENTINEL]["row"]["cells"] == {
        "name": "Jordan Reyes",
        "school": "Central High",
    }
    steps = {(step["name"], step["depth"]) for step in body["lineage"]}
    assert steps == {("Roster", 1), (PAYROLL_SENTINEL, 1), ("Roster export", 2)}


def test_a_property_hidden_from_the_viewer_is_not_revealed(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
    world: World,
) -> None:
    guest = _guest(publisher, visitor, mailbox, world)
    member = _staff_member(publisher, db_session, project, world)

    hidden = _value_source(visitor, world, guest, property_name="salary")
    shown = _value_source(visitor, world, member, property_name="salary")

    assert hidden.status_code == 404, hidden.text
    assert str(SALARY_SENTINEL) not in hidden.text
    assert "salary" not in hidden.text
    assert shown.status_code == 200, shown.text


def test_a_record_the_viewer_may_not_read_is_the_uniform_not_found(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    mailbox: _Mailbox,
    world: World,
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)
    restrict_record(db_session, world.keys, "entities", world.record, "staff")
    db_session.commit()

    response = _value_source(visitor, world, headers, property_name="school")
    missing = visitor.get(
        f"/api/public-apps/{world.link}/value-source",
        params={"entity_id": str(uuid.uuid4())},
        headers=headers,
    )

    assert response.status_code == 404
    assert missing.status_code == 404
    assert response.json() == missing.json()
    assert "Jordan Reyes" not in response.text


def test_a_value_names_exactly_one_record(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    world: World,
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)

    response = visitor.get(
        f"/api/public-apps/{world.link}/value-source",
        params={"entity_id": str(world.record), "relationship_id": str(uuid.uuid4())},
        headers=headers,
    )

    assert response.status_code == 422
