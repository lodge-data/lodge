"""Source references locate the full table, not a capped preview."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN, create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions import add_member

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def source_tenant(engine, project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    # Iceberg executes IO on background threads. Each admission needs its own
    # committed session, as in production, instead of the API fixture's shared
    # rollback session.
    with Session(engine) as session:
        if session.get(Tenant, project.tenant_id) is None:
            session.add(Tenant(id=project.tenant_id, name="Source test", slug="source-test"))
            session.commit()
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )


@pytest.fixture(autouse=True, params=[False, True], ids=["native", "iceberg"])
def table_storage(request, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", request.param)


def test_ontology_identity_locates_rows_beyond_preview(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Source identities",
        df=pd.DataFrame({"provider_id": list(range(1200)) + [1199], "value": range(1201)}),
        source_filename="identities.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Identity mapping",
        schema_fingerprint="test",
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        status="completed",
        schema_fingerprint="test",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            row_key="hashed-source-key",
            identity_values={"provider_id": 1199},
        )
    )
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            row_key="hashed-source-key",
            relationship_key="related-target",
            identity_values={"value": 17},
        )
    )
    db_session.commit()
    response = admin_client.get(
        f"/api/tables/{table.id}/source-row", params={"row_key": "hashed-source-key"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["first_row_index"] == 1199
    assert response.json()["matching_rows"] == 2
    assert response.json()["identity"] == {"provider_id": 1199}
    page = admin_client.get(f"/api/tables/{table.id}/preview", params={"offset": 1199, "limit": 1})
    assert page.json()["rows"] == [{"provider_id": 1199, "value": 1199}]

    conflicting_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Conflicting source identity",
        version=2,
        schema_fingerprint="test",
    )
    db_session.add(conflicting_mapping)
    db_session.flush()
    conflicting_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=conflicting_mapping.id,
        status="completed",
        schema_fingerprint="test",
    )
    db_session.add(conflicting_run)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=conflicting_mapping.id,
            materialization_run_id=conflicting_run.id,
            row_key="hashed-source-key",
            identity_values={"provider_id": 0},
        )
    )
    db_session.commit()
    conflict = admin_client.get(
        f"/api/tables/{table.id}/source-row", params={"row_key": "hashed-source-key"}
    )
    assert conflict.status_code == 409, conflict.text


def test_preview_locator_opens_a_row_past_the_first_window(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Long source",
        df=pd.DataFrame({"provider_id": range(1200), "value": range(1200)}),
        source_filename="long.csv",
    )
    row_key = read_rows(db_session, table, include_internal_columns=True).rows[1199][
        INTERNAL_ROW_ID_COLUMN
    ]
    url = f"/api/tables/{table.id}/preview"

    found = admin_client.get(url, params={"limit": 1, "locator": f'{{"row_key": "{row_key}"}}'})
    assert found.status_code == 200, found.text
    [row] = found.json()["rows"]
    assert (row["provider_id"], row["value"]) == (1199, 1199)

    missing = admin_client.get(
        url, params={"limit": 1, "locator": f'{{"row_key": "{uuid.uuid4()}"}}'}
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["rows"] == []


def test_raw_source_row_id_and_missing_row(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Raw identities",
        df=pd.DataFrame({"name": ["Ada", "Grace"]}),
        source_filename="raw.csv",
    )
    rows = read_rows(db_session, table, include_internal_columns=True).rows
    response = admin_client.get(
        f"/api/tables/{table.id}/source-row", params={"row_key": rows[1][INTERNAL_ROW_ID_COLUMN]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["first_row_index"] == 1
    assert response.json()["matching_rows"] == 1
    missing = admin_client.get(
        f"/api/tables/{table.id}/source-row", params={"row_key": str(uuid.uuid4())}
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["first_row_index"] is None
    assert missing.json()["matching_rows"] == 0


def test_source_row_respects_history_and_project_access(
    admin_client: TestClient,
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="History",
        df=pd.DataFrame({"name": ["Ada", "Grace"]}),
        source_filename="history.csv",
    )
    old_transaction = table.live_transaction_id
    row_key = read_rows(db_session, table, include_internal_columns=True).rows[1][
        INTERNAL_ROW_ID_COLUMN
    ]
    create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="History",
        df=pd.DataFrame({"name": ["Katherine"]}),
        source_filename="history.csv",
        target_datatable_id=table.id,
    )
    branch = DataTableBranch(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        name="Frozen",
        head_transaction_id=old_transaction,
    )
    db_session.add(branch)
    db_session.commit()
    # Both clients share a transport; restore the admin token after the
    # user fixture installs its own authorization header.
    from backend.models.access.users import User
    from backend.tests.conftest import _token_for

    admin = db_session.get(User, project.owner_id)
    assert admin is not None
    admin_headers = {"Authorization": f"Bearer {_token_for(admin)}"}
    url = f"/api/tables/{table.id}/source-row"
    assert user_client.get(url, params={"row_key": row_key}).status_code == 404
    current = admin_client.get(url, params={"row_key": row_key}, headers=admin_headers)
    assert current.status_code == 200, current.text
    assert current.json()["matching_rows"] == 0
    for pin in [{"branch": str(branch.id)}, {"as_of_transaction": str(old_transaction)}]:
        response = admin_client.get(url, params={"row_key": row_key, **pin}, headers=admin_headers)
        assert response.status_code == 200, response.text
        assert response.json()["first_row_index"] == 1
        assert response.json()["transaction_id"] == str(old_transaction)
    wrong = admin_client.get(
        url,
        params={
            "row_key": row_key,
            "branch": str(branch.id),
            "as_of_transaction": str(table.live_transaction_id),
        },
        headers=admin_headers,
    )
    assert wrong.status_code == 404, wrong.text


def test_source_row_enforces_content_policy(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Restricted source",
        df=pd.DataFrame({"name": ["Ada"]}),
        source_filename="restricted.csv",
    )
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    project.export_controls = {"classification": "ITAR"}
    db_session.add(project)
    db_session.commit()
    response = user_client.get(
        f"/api/tables/{table.id}/source-row", params={"row_key": "restricted-row"}
    )
    assert response.status_code == 403, response.text
