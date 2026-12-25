# ruff: noqa: F811

"""Routes a tenant capability gates act on, and report, the tenant's rows for a non-member.

Each test runs the route as a holder who is a member of no project and checks the
result matches the tenant administrator's, and that mutations changed the rows
themselves (the database, not only the response).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.knowledge.entities import Entity
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.tests.api.access.test_tenant_capability_read_routes import (  # noqa: F401
    DOCUMENTS,
    _api,
    holder,
    world,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _register_partitions(session: Session, documents: list[Any]) -> None:
    for document in documents:
        add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(document.id))
    session.commit()


# ---------------------------------------------------------------------------
# Quality rules
# ---------------------------------------------------------------------------


def test_quality_rule_patch_and_run_act_on_the_rule_and_its_asset(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.ontology.manage")
    document = world["documents"][0]
    created = _api(
        client,
        world["admin"],
        "POST",
        "/api/admin/quality-rules",
        json={
            "asset_kind": "document",
            "asset_id": str(document.id),
            "name": "Has chunks",
            "rule_type": "not_null",
        },
    )
    assert created.status_code == 201, created.text
    url = f"/api/admin/quality-rules/{created.json()['id']}"
    patched = _api(client, person, "PATCH", url, json={"name": "Renamed by holder"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Renamed by holder"
    assert patched.json()["asset_name"] == document.title
    stored = db_session.execute(
        text("SELECT name FROM data_quality_rules WHERE id = :id"), {"id": created.json()["id"]}
    ).scalar_one()
    assert stored == "Renamed by holder"
    as_holder = _api(client, person, "POST", url + "/run")
    as_admin = _api(client, world["admin"], "POST", url + "/run")
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    assert as_holder.json()["latest_outcome"] == as_admin.json()["latest_outcome"] == "pass"
    assert as_holder.json()["latest_message"] == as_admin.json()["latest_message"]


# ---------------------------------------------------------------------------
# Connector sync runs, with the transform runs downstream of a sync
# ---------------------------------------------------------------------------


def test_connector_sync_runs_include_the_downstream_transform_runs(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.models.pipelines import (
        ManagedPipelineDefinition,
        ManagedPipelineNode,
        ManagedPipelineNodeType,
        ManagedPipelineRun,
        ManagedPipelineRunNode,
        ManagedPipelineRunStatus,
    )
    from backend.models.transforms import Transform, TransformKind
    from backend.tests.support.owner_privileges import schema_owner

    tenant, project, admin = world["a"].id, world["project"].id, world["admin"]
    connector = ConnectorConfig(
        tenant_id=tenant,
        project_id=project,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="x",
    )
    db_session.add(connector)
    db_session.flush()
    base = datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc)
    job = IngestionJob(
        project_id=project,
        started_by=admin.id,
        status="complete",
        job_type="connector_sync",
        connector_id=connector.id,
        total_files=10,
        processed_files=10,
        started_at=base,
        completed_at=base + timedelta(seconds=5),
    )
    db_session.add(job)
    db_session.flush()
    # Pipeline definitions are authored under edit access; the test writes them as the owner.
    owner = schema_owner(db_session)
    owner.__enter__()
    definition = ManagedPipelineDefinition(
        id=uuid.uuid4(), tenant_id=tenant, project_id=project, name="downstream", active_version=1
    )
    db_session.add(definition)
    db_session.flush()
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project,
        display_name="Clean recruits",
        kind=TransformKind.SQL.value,
        source_code="SELECT 1",
    )
    db_session.add(transform)
    db_session.flush()
    node = ManagedPipelineNode(
        id=uuid.uuid4(),
        tenant_id=tenant,
        definition_id=definition.id,
        project_id=project,
        node_key="clean_recruits",
        node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
        display_name="Clean recruits",
        config={"transform_id": str(transform.id)},
    )
    db_session.add(node)
    db_session.flush()
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project,
        definition_id=definition.id,
        definition_version=1,
        run_key=f"connector-completion:{uuid.uuid4()}",
        trigger_reason="connector_completion",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        input_fingerprints={
            "completed_connector_id": str(connector.id),
            "completed_ingestion_job_id": str(job.id),
        },
        started_at=base,
        completed_at=base + timedelta(seconds=20),
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        ManagedPipelineRunNode(
            id=uuid.uuid4(),
            tenant_id=tenant,
            run_id=run.id,
            definition_id=definition.id,
            node_id=node.id,
            project_id=project,
            node_key="clean_recruits",
            node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
            status=ManagedPipelineRunStatus.SUCCEEDED.value,
            attempt_count=1,
            counts={"row_count": 1234},
            started_at=base,
            completed_at=base + timedelta(seconds=12),
        )
    )
    db_session.flush()
    owner.__exit__(None, None, None)
    db_session.commit()
    person = holder(db_session, world, "tenant.integration.manage")
    url = f"/api/admin/connectors/{connector.id}/sync-runs"
    as_holder = _api(client, person, "GET", url)
    as_admin = _api(client, world["admin"], "GET", url)
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    assert as_holder.json() == as_admin.json()
    downstream = as_holder.json()[0]["downstream_transform_runs"]
    assert [(d["transform_name"], d["row_count"]) for d in downstream] == [("Clean recruits", 1234)]


# ---------------------------------------------------------------------------
# Collab state repair
# ---------------------------------------------------------------------------


def test_collab_state_repair_clears_the_rows_it_names(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    workspaces = [
        DocumentWorkspace(tenant_id=world["a"].id, project_id=world["project"].id, name=f"W{i}")
        for i in range(2)
    ]
    db_session.add_all(workspaces)
    db_session.commit()
    rows = [
        CollabDocument(
            tenant_id=world["a"].id,
            project_id=world["project"].id,
            asset_kind="document_workspace",
            asset_id=w.id,
            hocuspocus_name=f"doc-{uuid.uuid4().hex}",
            ydoc_state=b"\x00\x00",
            materialized_text="persisted text",
        )
        for w in workspaces
    ]
    db_session.add_all(rows)
    db_session.commit()
    ids = [str(row.id) for row in rows]
    person = holder(db_session, world, "tenant.realtime.manage")
    url = "/api/admin/realtime/collab-state/repair-empty-ydoc"
    preview = _api(client, world["admin"], "POST", url, json={"collab_document_ids": ids})
    repaired = _api(
        client, person, "POST", url, json={"collab_document_ids": ids, "dry_run": False}
    )
    assert preview.status_code == repaired.status_code == 200, repaired.text
    assert sorted(repaired.json()["repaired"]) == sorted(preview.json()["repaired"]) == sorted(ids)
    assert repaired.json()["skipped"] == []
    remaining = db_session.execute(
        text("SELECT count(*) FROM collab_documents WHERE id = ANY(:ids) AND ydoc_state IS NULL"),
        {"ids": [uuid.UUID(i) for i in ids]},
    ).scalar_one()
    assert remaining == 2


# ---------------------------------------------------------------------------
# Catalog pushes with the outbound client faked
# ---------------------------------------------------------------------------


class _Poster:
    posts: list[dict[str, Any]] = []

    def post(self, url: str, *, json_body: dict, headers: dict[str, str], timeout: float):
        type(self).posts.append({"url": url, "body": json_body})
        return (200, None)


def test_catalog_pushes_send_the_publication_for_a_holder(
    client: TestClient,
    db_session: Session,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.admin.integrations import datahub, openmetadata
    from backend.config import settings
    from backend.models.publishing import PublishedDataset

    for name, value in (
        ("datahub_enabled", True),
        ("datahub_gms_url", "https://datahub.test"),
        ("openmetadata_enabled", True),
        ("openmetadata_url", "https://openmetadata.test"),
    ):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(datahub, "_HttpxPoster", _Poster)
    monkeypatch.setattr(openmetadata, "_HttpxPoster", _Poster)
    publication = PublishedDataset(
        tenant_id=world["a"].id,
        project_id=world["project"].id,
        source_type="datatable",
        source_name_at_publish="Source",
        published_by=world["admin"].id,
        visibility="org",
        label="Published for the catalog",
    )
    db_session.add(publication)
    db_session.commit()
    person = holder(db_session, world, "tenant.integration.manage")
    for tool in ("datahub", "openmetadata"):
        _Poster.posts.clear()
        as_holder = _api(client, person, "POST", f"/api/admin/{tool}/push/{publication.id}")
        holder_posts = list(_Poster.posts)
        _Poster.posts.clear()
        as_admin = _api(client, world["admin"], "POST", f"/api/admin/{tool}/push/{publication.id}")
        assert as_holder.status_code == as_admin.status_code == 200, (tool, as_holder.text)
        assert as_holder.json() == as_admin.json(), tool
        assert as_holder.json()["success"] is True, tool
        assert holder_posts and holder_posts == list(_Poster.posts), tool
        assert "Published for the catalog" in str(holder_posts), tool


# ---------------------------------------------------------------------------
# Access dimension keys and per-person view
# ---------------------------------------------------------------------------


def test_access_dimension_keys_and_one_person_match_the_administrator(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    project = world["project"]
    record = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Keyed Record",
        mention_count=1,
    )
    db_session.add(record)
    db_session.commit()
    base = f"/api/admin/access/projects/{project.id}"
    created = _api(
        client,
        world["admin"],
        "POST",
        f"{base}/dimensions",
        json={"kind": "scope", "key": "athletes", "name": "Athletes"},
    )
    assert created.status_code == 201, created.text
    dimension = created.json()["id"]
    key = _api(
        client,
        world["admin"],
        "POST",
        f"{base}/dimensions/{dimension}/keys",
        json={"value": str(record.id), "name": str(record.id)},
    )
    assert key.status_code == 201, key.text
    person = holder(db_session, world, "access.rules.read")

    keys_url = f"{base}/dimensions/{dimension}/keys"
    as_holder = _api(client, person, "GET", keys_url)
    as_admin = _api(client, world["admin"], "GET", keys_url)
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    assert as_holder.json() == as_admin.json()
    # The key made from a record id is named by the record itself.
    assert [item["name"] for item in as_holder.json()["keys"]] == ["Keyed Record (person)"]

    person_url = f"{base}/people/user/{world['admin'].id}"
    one_holder = _api(client, person, "GET", person_url)
    one_admin = _api(client, world["admin"], "GET", person_url)
    assert one_holder.status_code == one_admin.status_code == 200, one_holder.text
    assert one_holder.json() == one_admin.json()


# ---------------------------------------------------------------------------
# Share links
# ---------------------------------------------------------------------------


def test_share_link_issue_creates_the_link_for_a_holder_as_for_the_administrator(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    person = holder(db_session, world, "tenant.integration.manage")
    document = world["documents"][0]
    body = {"asset_kind": "document", "asset_id": str(document.id), "max_views": 5}
    issued = _api(client, person, "POST", "/api/share-links", json=body)
    by_admin = _api(client, world["admin"], "POST", "/api/share-links", json=body)
    assert issued.status_code == by_admin.status_code == 201, (issued.text, by_admin.text)
    link = issued.json()
    assert (link["asset_kind"], link["asset_id"], link["max_views"]) == (
        "document",
        str(document.id),
        5,
    )
    assert link["plaintext"] and link["plaintext"] != by_admin.json()["plaintext"]
    stored = db_session.execute(
        text("SELECT created_by, max_views FROM asset_share_links WHERE id = :i"), {"i": link["id"]}
    ).one()
    assert (stored.created_by, stored.max_views) == (person.id, 5)
