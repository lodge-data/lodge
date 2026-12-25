"""Viewing content in Lodge is a read; downloading it is an export.

Every case runs through the real API as a project member under row security.
A record readable but restricted from export is still shown inline, its
download is refused with a 403 that carries no restricted value, the same
record downloads once the person holds the export key, and a playback URL
rechecks read access at redemption so revocation refuses it.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db import session as db_session_module
from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.file_asset import FileAsset
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule, RecordSelector
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.conftest import _token_for
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.support.data_access import AccessFixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SECRET_BYTES = b"Restricted original bytes: account 4411"
SECRET_TEXT = "Restricted original bytes: account 4411"


class Export:
    """A member, the project's storage and the export rule's grant switch."""

    def __init__(self, world: World, client: TestClient, storage: LocalFilesystemBackend) -> None:
        self.w, self.f, self.client, self.storage = world, world.f, client, storage
        self.grant_source = uuid.uuid4()
        with Session(world.owner_engine) as owner:
            owner.execute(
                text(
                    "INSERT INTO access_key_authorities(project_id,tenant_id,dimension_id,"
                    "key_id,holder_kind,holder_id,may_assign,may_grant,may_remove) "
                    "SELECT :p,:t,dimension_id,id,'user',:u,true,true,true "
                    "FROM access_keys WHERE id=:k ON CONFLICT DO NOTHING"
                ),
                {"p": self.f.project, "t": self.f.tenant, "u": self.user_id, "k": self.f.marking},
            )
            actor = owner.get(User, self.user_id)
            assert actor is not None
            # The pipeline run routes are a tenant administration surface.
            actor.is_admin = True
            owner.add(actor)
            owner.commit()
            owner.refresh(actor)
            self.headers = {
                "Authorization": "Bearer " + _token_for(actor),
                "X-Tenant-Id": str(self.f.tenant),
            }

    @property
    def user_id(self) -> uuid.UUID:
        return uuid.UUID(self.f.principal.principal_id)

    def restrict(
        self,
        kind: AssetKind,
        *,
        properties: frozenset[str] = frozenset(),
        operation: str = "export",
    ) -> None:
        """Restrict one operation on every record of ``kind`` (or those columns)."""
        with Session(self.w.owner_engine) as owner:
            create_rule(
                owner,
                self.f.project,
                _actor(self.f),
                name=f"No {operation} of {kind.value}",
                rule=ClassificationRule(
                    selector=RecordSelector(asset_kinds=frozenset({kind})),
                    markings=frozenset({self.f.marking}),
                    properties=properties,
                    operations=frozenset({operation}),
                ),
            )
            owner.commit()
        _run(self.w.owner_engine)

    def hold_export_key(self, held: bool) -> None:
        with Session(self.w.owner_engine) as owner:
            replace_principal_grants(
                owner,
                self.f.project,
                self.f.principal,
                source_kind="direct",
                source_id=self.grant_source,
                key_ids=[self.f.marking] if held else [],
            )
            owner.commit()

    def get(self, url: str, **kwargs):
        return self.client.get(url, headers=self.headers, **kwargs)

    def post(self, url: str, **kwargs):
        return self.client.post(url, headers=self.headers, **kwargs)

    def add(self, row):
        with Session(self.w.owner_engine) as owner:
            owner.add(row)
            owner.commit()
            owner.refresh(row)
        return row


@pytest.fixture
def export(
    access_fixture: AccessFixture,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    engine,
    owner_engine,
) -> Iterator[Export]:
    # Native storage only: the governed selection is shared by both formats and
    # covered for Iceberg by the table reader suites.
    world = World(owner_engine, engine, access_fixture, STORAGE_FORMAT_NATIVE)
    storage = LocalFilesystemBackend(tmp_path / "objects")
    for target in (
        "backend.api.files.common.get_object_storage",
        "backend.api.documents.get_object_storage",
        "backend.api.document_workspaces.attachments.get_object_storage",
    ):
        monkeypatch.setattr(target, lambda: storage)
    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    yield Export(world, client, storage)


def _refused(response, *, secret: str = SECRET_TEXT) -> None:
    assert response.status_code == 403, response.text
    assert secret not in response.text


def _file(e: Export, name: str, content_type: str) -> FileAsset:
    key = f"files/{uuid.uuid4()}/{name}"
    e.storage.put(key, SECRET_BYTES, content_type=content_type)
    return e.add(
        FileAsset(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            name=name,
            filename=name,
            content_type=content_type,
            blob_key=key,
            size_bytes=len(SECRET_BYTES),
        )
    )


def _viewed(response, *, content: bytes = SECRET_BYTES) -> None:
    assert response.status_code in (200, 206), response.text
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.content == content


def _downloaded(response, *, content: bytes = SECRET_BYTES) -> None:
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content == content


def test_file_view_needs_read_and_download_needs_export(export: Export) -> None:
    e = export
    photo = _file(e, "photo.png", "image/png")
    binary = _file(e, "ledger.bin", "application/octet-stream")
    view = f"/api/projects/{e.f.project}/files/{photo.id}/content"
    download = view + "?download=1"
    _viewed(e.get(view))
    _downloaded(e.get(download))

    e.restrict(AssetKind.FILE)
    # Readable in Lodge, not downloadable.
    _viewed(e.get(view))
    _refused(e.get(download))
    # A type that cannot be shown inline is always a download.
    _refused(e.get(f"/api/projects/{e.f.project}/files/{binary.id}/content"))
    assert e.get(f"/api/projects/{e.f.project}/files/{photo.id}").status_code == 200

    e.hold_export_key(True)
    _downloaded(e.get(download))


def test_media_playback_is_a_read_rechecked_when_redeemed(export: Export) -> None:
    e = export
    video = _file(e, "game.mp4", "video/mp4")
    mint = f"/api/projects/{e.f.project}/files/{video.id}/media-url"
    e.restrict(AssetKind.FILE, operation="export")
    # Playback is viewing: an export restriction does not stop it.
    minted = e.post(mint)
    assert minted.status_code == 200, minted.text
    url = minted.json()["url"]
    assert url.startswith("/api/media/m2.")
    first = e.client.get(url, headers={"Range": "bytes=0-9"})
    assert first.status_code == 206, first.text
    assert first.content == SECRET_BYTES[:10]

    # Losing read access between issuance and redemption refuses the URL.
    e.restrict(AssetKind.FILE, operation="read")
    revoked = e.client.get(url, headers={"Range": "bytes=10-19"})
    _refused(revoked)
    assert revoked.json() == {"detail": "invalid token"}


def test_document_original_view_needs_read_and_download_needs_export(export: Export) -> None:
    e = export
    key = f"documents/{uuid.uuid4()}/original.txt"
    e.storage.put(key, SECRET_BYTES, content_type="text/plain")
    document = e.add(
        Document(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            title="Ledger",
            source_path="/ledger.txt",
            mime_type="text/plain",
            original_blob_key=key,
            chunk_count=1,
        )
    )
    e.add(
        DocumentChunk(
            document_id=document.id,
            tenant_id=e.f.tenant,
            chunk_index=0,
            content=SECRET_TEXT,
            token_count=5,
        )
    )
    view = f"/api/documents/{document.id}/original"
    download = view + "?download=1"
    _viewed(e.get(view))
    _downloaded(e.get(download))

    e.restrict(AssetKind.DOCUMENT)
    _viewed(e.get(view))
    _refused(e.get(download))

    e.hold_export_key(True)
    _downloaded(e.get(download))


def test_workspace_export_and_attachment_download_need_export(export: Export) -> None:
    e = export
    workspace = e.add(
        DocumentWorkspace(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            name="Memo",
            materialized_text=SECRET_TEXT,
            legacy_blocknote_json={
                "format": "blocknote",
                "schema_version": 1,
                "blocks": [
                    {
                        "id": "p",
                        "type": "paragraph",
                        "props": {},
                        "content": [{"type": "text", "text": SECRET_TEXT, "styles": {}}],
                        "children": [],
                    }
                ],
            },
        )
    )
    key = f"document-workspace-attachments/{workspace.id}/{uuid.uuid4()}"
    e.storage.put(key, SECRET_BYTES, content_type="text/plain")
    attachment = e.add(
        DocumentWorkspaceAttachment(
            workspace_id=workspace.id,
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            blob_key=key,
            filename="note.txt",
            content_type="text/plain",
            size_bytes=len(SECRET_BYTES),
            uploaded_by=e.user_id,
        )
    )
    export_url = f"/api/document-workspaces/{workspace.id}/export?format=markdown"
    view = f"/api/document-workspaces/{workspace.id}/attachments/{attachment.id}/content"
    download = view + "?download=1"
    allowed = e.get(export_url)
    assert allowed.status_code == 200, allowed.text
    assert allowed.headers["content-disposition"].startswith("attachment;")
    assert SECRET_TEXT in allowed.text
    _viewed(e.get(view))
    _downloaded(e.get(download))

    e.restrict(AssetKind.DOCUMENT_WORKSPACE)
    _refused(e.get(export_url))
    _refused(e.get(download))
    # The workspace and its attachments stay readable in Lodge.
    _viewed(e.get(view))
    assert e.get(f"/api/document-workspaces/{workspace.id}").status_code == 200

    e.hold_export_key(True)
    assert SECRET_TEXT in e.get(export_url).text
    _downloaded(e.get(download))


def _table_output(e: Export) -> str:
    definition = e.add(
        ManagedPipelineDefinition(
            tenant_id=e.f.tenant,
            project_id=e.f.project,
            name="Games export",
            workspace_kind="workflow_automation",
        )
    )
    run = e.add(
        ManagedPipelineRun(
            tenant_id=e.f.tenant,
            project_id=e.f.project,
            definition_id=definition.id,
            run_key=f"manual:export-enforcement:{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            status="succeeded",
            actor_id=e.user_id,
        )
    )
    node = e.add(
        ManagedPipelineRunNode(
            tenant_id=e.f.tenant,
            project_id=e.f.project,
            definition_id=definition.id,
            run_id=run.id,
            node_key="games",
            node_type="transform",
            status="succeeded",
            output_assets=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": str(e.w.table_id),
                    "display_name": "games",
                }
            ],
        )
    )
    # A step's saved output carries the access evidence its run sealed, as in
    # production; without it the download is refused before any export rule.
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.projects.projects import Project
    from backend.modules.managed_pipelines.actor_access import actor_reader
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot
    from backend.modules.managed_pipelines.runtime.snapshot_capture import table_evidence

    own = {"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(e.w.table_id)}
    # The producing run read the whole table; each test then narrows what the
    # downloading viewer holds.
    e.w.grant(e.f.first, e.f.second)
    with (
        tenant_scope(e.f.tenant),
        principal_scope(AccessPrincipal("user", str(e.user_id))),
        Session(e.w.engine) as governed,
    ):
        project = governed.get(Project, e.f.project)
        stored = governed.get(ManagedPipelineRunNode, node.id)
        with actor_reader(governed, project, e.user_id) as reader:
            reads, exports = table_evidence(reader, project, e.user_id, [own])
        sealed = capture_snapshot(
            governed,
            project,
            stored,
            stored.output_assets[0],
            actor_id=e.user_id,
            sources=[own],
            parents=[],
            table_read_tuples=reads,
            table_export_tuples=exports,
        )
        governed.commit()
    with Session(e.w.owner_engine) as owner:
        stored = owner.get(ManagedPipelineRunNode, node.id)
        stored.output_assets = [sealed]
        owner.add(stored)
        owner.commit()
    return f"/api/admin/pipelines/runs/{run.id}/nodes/games/outputs/0/download"


def _csv(response) -> list[dict[str, str]]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.text)))


def test_run_output_export_refuses_an_export_restricted_column(export: Export) -> None:
    """A saved run output is released whole or not at all.

    Inline viewing is a read and still shows the column. Exporting refuses the
    whole output, without leaking the restricted value, until the viewer holds
    the export key; revoking it refuses the next export. Column-by-column
    selection is offered by the table's own Library export, not by run outputs.
    """
    e = export
    e.w.grant(e.f.first, e.f.second)
    url = _table_output(e)
    complete = _csv(e.get(url, params={"format": "csv"}))
    assert [row["score"] for row in complete] == [str(i * 10) for i in range(10)]

    e.restrict(AssetKind.DATATABLE, properties=frozenset({"score"}))
    viewed = e.get(url, params={"format": "json", "inline": "true"})
    assert viewed.status_code == 200, viewed.text
    assert viewed.headers["content-disposition"].startswith("inline;")
    assert [row["score"] for row in viewed.json()] == [i * 10 for i in range(10)]
    _refused(e.get(url, params={"format": "csv"}), secret="90")
    _refused(e.get(url, params={"format": "csv", "columns": ["id", "name"]}), secret="90")

    e.hold_export_key(True)
    granted = _csv(e.get(url, params={"format": "csv"}))
    assert [row["score"] for row in granted] == [str(i * 10) for i in range(10)]

    # Revoking between requests refuses the next export.
    e.hold_export_key(False)
    _refused(e.get(url, params={"format": "xlsx"}), secret="90")


def test_run_output_export_never_releases_rows_the_viewer_cannot_read(export: Export) -> None:
    """A viewer who cannot read every row the run saved gets nothing, not a subset."""
    e = export
    url = _table_output(e)
    e.w.grant(e.f.first)
    refused = e.get(url, params={"format": "csv"})
    assert refused.status_code == 403, refused.text
    for hidden in ("1", "3", "5", "7"):
        assert f"\n{hidden}," not in refused.text


def test_lineage_bundle_refuses_an_unexportable_origin(export: Export) -> None:
    e = export
    e.w.grant(e.f.first, e.f.second)
    url = f"/api/assets/datatable/{e.w.table_id}/lineage-bundle.zip"
    assert e.get(url).status_code == 200
    e.restrict(AssetKind.DATATABLE, properties=frozenset({"score"}))
    _refused(e.get(url), secret="90")
    e.hold_export_key(True)
    assert e.get(url).status_code == 200


def test_publication_requires_export_of_its_source(export: Export) -> None:
    e = export
    workspace = e.add(
        DocumentWorkspace(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            name="Published memo",
            materialized_text=SECRET_TEXT,
        )
    )
    e.restrict(AssetKind.DOCUMENT_WORKSPACE)
    body = {
        "source_type": "document_workspace",
        "source_id": str(workspace.id),
        "label": "Memo",
        "visibility": "org",
    }
    _refused(e.post(f"/api/projects/{e.f.project}/publications", json=body))


def _games_network(e: Export) -> NetworkWorkspace:
    mapping = e.add(
        NetworkMapping(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            display_name="Games network",
            node_table_id=e.w.table_id,
            node_id_col="id",
            node_label_col="name",
            edge_source_col="id",
            edge_target_col="id",
            filters=[{"col": "score", "type": "range", "display_name": "Score"}],
        )
    )
    return e.add(
        NetworkWorkspace(
            project_id=e.f.project,
            tenant_id=e.f.tenant,
            name="Games network",
            source_type="mapping",
            mapping_id=mapping.id,
        )
    )


def test_network_publication_requires_export_of_its_mapping_tables(export: Export) -> None:
    e = export
    e.w.grant(e.f.first, e.f.second)
    workspace = _games_network(e)
    body = {
        "source_type": "network",
        "source_id": str(workspace.id),
        "label": "Games",
        "visibility": "org",
    }
    url = f"/api/projects/{e.f.project}/publications"

    # Reading the table in Lodge shows the export-only column; publishing the
    # network on it would copy that column to every publication reader.
    e.restrict(AssetKind.DATATABLE, properties=frozenset({"score"}))
    refused = e.post(url, json=body)
    _refused(refused, secret="90")
    assert "Select the columns to export" in refused.json()["detail"]
    listed = e.get(url)
    assert listed.status_code == 200, listed.text
    assert listed.json() == []

    e.hold_export_key(True)
    try:
        created = e.post(url, json=body)
        assert created.status_code == 201, created.text
        published = e.get(f"/api/publications/{created.json()['id']}")
        assert published.status_code == 200, published.text
        nodes = published.json()["payload"]["nodes"]
        assert sorted(node["score"] for node in nodes) == [i * 10 for i in range(10)]
    finally:
        # The publication's lineage edge names the publisher, whom the access
        # fixture deletes afterwards.
        with Session(e.w.owner_engine) as owner:
            owner.execute(text("DELETE FROM asset_edges WHERE created_by = :u"), {"u": e.user_id})
            owner.commit()
