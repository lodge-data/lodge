"""GET/POST /api/tables/{table_id}/derived-from: what a table was made from."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.tables.derivation import DERIVED_FROM
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.support.cross_project_world import add_project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

METHOD = "Colour-segmented from the plan's development area fill and georeferenced."


def _save[T](session: Session, row: T) -> T:
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _table(session: Session, project: Project) -> DataTable:
    return _save(
        session,
        DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Digitized areas",
            pg_table_name=f"derivation_{uuid.uuid4().hex}",
        ),
    )


def _file(session: Session, project: Project) -> FileAsset:
    return _save(
        session,
        FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Revised concept plan",
            filename="plan.png",
            content_type="image/png",
            size_bytes=64,
            blob_key=f"files/test/{uuid.uuid4().hex}.png",
        ),
    )


def _document(session: Session, project: Project) -> Document:
    return _save(
        session,
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Proposed conditions",
            source_path=f"/seed/{uuid.uuid4().hex}.pdf",
            chunk_count=0,
        ),
    )


def _edges(session: Session, table: DataTable) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge).where(
                AssetEdge.downstream_id == table.id, AssetEdge.edge_type == DERIVED_FROM
            )
        ).all()
    )


def test_records_file_and_document_page_sources(
    admin_client: TestClient, project: Project, db_session: Session, admin_user: User
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)
    conditions = _document(db_session, project)

    res = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={
            "sources": [
                {"kind": "file", "id": str(plan.id)},
                {"kind": "document", "id": str(conditions.id), "page_number": 3},
            ],
            "method": METHOD,
        },
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["withheld_count"] == 0
    assert [(s["kind"], s["id"], s["page_number"], s["method"]) for s in body["sources"]] == [
        ("file", str(plan.id), None, METHOD),
        ("document", str(conditions.id), 3, METHOD),
    ]
    edges = _edges(db_session, table)
    assert len(edges) == 2
    for edge in edges:
        assert edge.downstream_kind == "datatable"
        assert edge.emitter_kind == EMITTER_KIND_USER_DIRECT
        assert edge.created_by == admin_user.id
        assert edge.tenant_id == table.tenant_id
    page_edge = next(edge for edge in edges if edge.upstream_kind == "document")
    assert page_edge.locator == {"page_number": 3}

    read = admin_client.get(f"/api/tables/{table.id}/derived-from")
    assert read.status_code == 200, read.text
    assert read.json() == body


def test_recording_the_same_source_again_is_a_no_op(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)
    payload = {"sources": [{"kind": "file", "id": str(plan.id)}], "method": METHOD}

    assert (
        admin_client.post(f"/api/tables/{table.id}/derived-from", json=payload).status_code == 201
    )
    again = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={**payload, "method": "A different description."},
    )

    assert again.status_code == 201, again.text
    assert [s["method"] for s in again.json()["sources"]] == [METHOD]
    assert len(_edges(db_session, table)) == 1


def test_upstream_lineage_walks_to_the_recorded_sources(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)
    admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={"sources": [{"kind": "file", "id": str(plan.id)}], "method": METHOD},
    )

    res = admin_client.get(f"/api/assets/datatable/{table.id}/lineage?direction=upstream&full=true")

    assert res.status_code == 200, res.text
    assert ("file", str(plan.id)) in {(n["kind"], n["id"]) for n in res.json()["nodes"]}


def test_page_number_only_for_documents(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)

    res = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={
            "sources": [{"kind": "file", "id": str(plan.id), "page_number": 2}],
            "method": METHOD,
        },
    )

    assert res.status_code == 422
    assert "page_number applies only to a document source" in res.text
    assert _edges(db_session, table) == []


def test_the_same_source_twice_in_one_call_is_recorded_once(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)
    source = {"kind": "file", "id": str(plan.id)}

    res = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={"sources": [source, source], "method": METHOD},
    )

    assert res.status_code == 201, res.text
    assert len(res.json()["sources"]) == 1
    assert len(_edges(db_session, table)) == 1


def test_refuses_self_derivation(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    table = _table(db_session, project)

    res = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={"sources": [{"kind": "datatable", "id": str(table.id)}], "method": METHOD},
    )

    assert res.status_code == 400
    assert _edges(db_session, table) == []


def test_refuses_a_source_from_another_project_and_writes_nothing(
    admin_client: TestClient, project: Project, db_session: Session, admin_user: User
) -> None:
    table = _table(db_session, project)
    plan = _file(db_session, project)
    other = add_project(db_session, admin_user.id, "Other project", tenant_id=project.tenant_id)
    db_session.commit()
    elsewhere = _file(db_session, other)

    res = admin_client.post(
        f"/api/tables/{table.id}/derived-from",
        json={
            "sources": [
                {"kind": "file", "id": str(plan.id)},
                {"kind": "file", "id": str(elsewhere.id)},
            ],
            "method": METHOD,
        },
    )

    assert res.status_code == 404
    assert _edges(db_session, table) == []


def test_unknown_table_is_404(
    admin_client: TestClient, project: Project, db_session: Session
) -> None:
    plan = _file(db_session, project)

    res = admin_client.post(
        f"/api/tables/{uuid.uuid4()}/derived-from",
        json={"sources": [{"kind": "file", "id": str(plan.id)}], "method": METHOD},
    )

    assert res.status_code == 404
