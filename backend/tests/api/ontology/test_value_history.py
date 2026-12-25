"""The value menu's History: a value's past values and a counted set's changes, with causes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_snapshot
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
FIRST_RUN = NOW - timedelta(hours=3)
SECOND_RUN = NOW - timedelta(hours=1)


@pytest.fixture(autouse=True)
def source_tenant(engine, project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    with Session(engine) as session:
        if session.get(Tenant, project.tenant_id) is None:
            session.add(Tenant(id=project.tenant_id, name="History test", slug="history-test"))
            session.commit()
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )


@pytest.fixture(autouse=True)
def local_store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> LocalFilesystemBackend:
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    return store


class Sheet:
    """A synced invoice sheet read by two mapping runs, the amount of A1 changed between."""

    def __init__(self, session: Session, project: Project):
        self.table = create_table_from_dataframe(
            session=session,
            project_id=project.id,
            display_name="Invoices sheet",
            df=pd.DataFrame({"key": ["A1", "B2"], "amount": [300, 120]}),
            source_filename="invoices.csv",
        )
        session.commit()
        session.refresh(self.table)
        first_tx = self.table.live_transaction_id
        second = commit_snapshot(
            session,
            datatable_id=self.table.id,
            df=pd.DataFrame({"key": ["A1", "B2"], "amount": [450, 120]}),
            schema_snapshot=self.table.columns,
            idempotency_key=f"history-{uuid.uuid4().hex}",
        )
        session.commit()
        self.mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=self.table.id,
            status="active",
            name="Invoice (sheet)",
            schema_fingerprint="schema",
            mapping_config={
                "entity_type": "history_invoice",
                "name_column": "key",
                "property_mappings": [{"property": "amount", "column": "amount"}],
            },
        )
        session.add(self.mapping)
        session.flush()
        self.first_run = self._run(session, project, first_tx, FIRST_RUN)
        self.second_run = self._run(session, project, second.transaction_id, SECOND_RUN)
        session.commit()

    def _run(
        self, session: Session, project: Project, tx: uuid.UUID | None, started: datetime
    ) -> TabularOntologyMaterializationRun:
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=self.table.id,
            mapping_id=self.mapping.id,
            schema_fingerprint="schema",
            status="completed",
            row_count=2,
            entity_count=2,
            source_transaction_id=tx,
            started_at=started,
            completed_at=started + timedelta(minutes=2),
        )
        session.add(run)
        session.flush()
        return run

    def invoice(
        self,
        session: Session,
        project: Project,
        key: str,
        amount: int,
        *,
        created: datetime,
        archived: datetime | None = None,
    ) -> Entity:
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="history_invoice",
            canonical_name=key,
            properties={"amount": amount},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=self.table.id,
            source_mapping_id=self.mapping.id,
            created_at=created,
            archived_at=archived,
        )
        session.add(entity)
        session.flush()
        session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=self.table.id,
                mapping_id=self.mapping.id,
                materialization_run_id=self.first_run.id,
                entity_id=entity.id,
                row_key=key,
                source_columns={"amount": "amount"},
                identity_values={"key": key},
            )
        )
        session.commit()
        return entity


def _at(minutes_into: int, run_start: datetime) -> datetime:
    return run_start + timedelta(minutes=minutes_into)


def test_a_sheet_change_shows_as_the_amounts_history_with_its_run_and_version(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    invoice = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))

    response = admin_client.get(
        f"/api/ontology/entities/{invoice.id}/history", params={"property_name": "amount"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current"]["value"] == 450
    changes = [event for event in body["events"] if event["kind"] == "source_change"]
    assert len(changes) == 1
    change = changes[0]
    assert (change["previous_value"], change["value"]) == (300, 450)
    assert change["source"]["table_id"] == str(sheet.table.id)
    assert change["source"]["column"] == "amount"
    cause = change["cause"]
    assert cause["run_id"] == str(sheet.second_run.id)
    assert cause["source"]["previous_committed_at"] is not None
    assert cause["source"]["same_version"] is False
    assert body["next_cursor"] is None


def test_a_row_unchanged_across_versions_has_no_change_event(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    invoice = sheet.invoice(db_session, project, "B2", 120, created=_at(1, FIRST_RUN))

    response = admin_client.get(
        f"/api/ontology/entities/{invoice.id}/history", params={"property_name": "amount"}
    )

    assert response.status_code == 200, response.text
    assert not [event for event in response.json()["events"] if event["kind"] == "source_change"]


def test_a_bad_cursor_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    invoice = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))

    response = admin_client.get(
        f"/api/ontology/entities/{invoice.id}/history",
        params={"property_name": "amount", "cursor": "not-a-cursor"},
    )

    assert response.status_code == 422


def test_a_count_history_places_each_entry_and_exit_in_the_run_that_caused_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    kept = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))
    dropped = sheet.invoice(
        db_session,
        project,
        "C3",
        90,
        created=_at(1, FIRST_RUN),
        archived=_at(1, SECOND_RUN),
    )

    response = admin_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(kept.id)]}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count_now"] == 1
    assert body["member_count"] == 1
    left, entered = body["batches"]
    assert left["cause"]["run_id"] == str(sheet.second_run.id)
    assert [record["id"] for record in left["left"]] == [str(dropped.id)]
    assert left["left"][0]["counted_now"] is False
    assert (left["count_before"], left["count_after"]) == (2, 1)
    assert entered["cause"]["run_id"] == str(sheet.first_run.id)
    assert {record["id"] for record in entered["entered"]} == {str(kept.id), str(dropped.id)}
    assert (entered["count_before"], entered["count_after"]) == (0, 2)
    assert body["next_cursor"] is None

    more = admin_client.post(
        "/api/ontology/value-history/records/batch",
        json={
            "entity_ids": [str(kept.id)],
            "key": entered["key"],
            "side": "entered",
            "offset": 0,
            "as_of": body["as_of"],
        },
    )
    assert more.status_code == 200, more.text
    assert more.json()["total"] == 2
    assert more.json()["next_offset"] is None


def test_an_unknown_batch_key_is_not_found(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    kept = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))

    response = admin_client.post(
        "/api/ontology/value-history/records/batch",
        json={
            "entity_ids": [str(kept.id)],
            "key": "run|00000000-0000-0000-0000-000000000000",
            "side": "left",
            "offset": 0,
            "as_of": NOW.isoformat(),
        },
    )

    assert response.status_code == 404


def test_a_reader_outside_the_project_gets_no_history(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    invoice = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))

    single = user_client.get(
        f"/api/ontology/entities/{invoice.id}/history", params={"property_name": "amount"}
    )
    counted = user_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(invoice.id)]}
    )

    assert single.status_code in {403, 404}
    assert counted.status_code in {403, 404}
    assert "450" not in single.text and "450" not in counted.text


def test_records_from_unrelated_ids_are_not_found(admin_client: TestClient) -> None:
    response = admin_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(uuid.uuid4())]}
    )

    assert response.status_code == 404


def _viewer_member(session: Session, project: Project, user: User) -> None:
    add_member(
        session, project_id=project.id, user_id=user.id, role="viewer", added_by=project.owner_id
    )
    session.commit()


def test_a_restricted_record_is_neither_counted_nor_named_in_a_count_history(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    kept = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))
    secret = sheet.invoice(
        db_session, project, "Secret 9", 90, created=_at(1, FIRST_RUN), archived=_at(1, SECOND_RUN)
    )
    kept_id, secret_id = kept.id, secret.id
    _viewer_member(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "invoice_access", ["finance"])
    restrict_entity(db_session, defined, secret_id, "finance")
    db_session.commit()

    denied = user_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(kept_id)]}
    )
    single = user_client.get(f"/api/ontology/entities/{secret_id}/history")

    assert denied.status_code == 200, denied.text
    body = denied.json()
    assert [batch["entered_count"] for batch in body["batches"]] == [1]
    assert "Secret 9" not in denied.text and str(secret_id) not in denied.text
    assert single.status_code == 404

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "finance")
    db_session.commit()
    cleared = user_client.post(
        "/api/ontology/value-history/records", json={"entity_ids": [str(kept_id)]}
    )
    assert cleared.status_code == 200, cleared.text
    assert str(secret_id) in cleared.text


def test_a_record_with_a_protected_value_has_no_history_for_a_reader_without_clearance(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    sheet = Sheet(db_session, project)
    invoice = sheet.invoice(db_session, project, "A1", 450, created=_at(1, FIRST_RUN))
    _viewer_member(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "amount_access", ["finance"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["finance"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            invoice.id,
            uuid.uuid4(),
            {"amount": requirement},
        )
    db_session.commit()

    response = user_client.get(
        f"/api/ontology/entities/{invoice.id}/history", params={"property_name": "amount"}
    )

    assert response.status_code == 404
    assert "450" not in response.text and "300" not in response.text
