"""Tests for :class:`DocumentWorkspacePublishAdapter`.

Mirrors the network and transform adapter test files.
Covers:

- happy path: live workspace fields freeze into a payload that round-
  trips ``materialized_text``, ``materialized_json``, source-document
  pin, and the schema/source identifiers the publish service expects
- missing workspace row -> ``LookupError``
- cross-project ``source_id`` -> ``LookupError``

These three cases are the contract every adapter must satisfy.
Without an explicit test, a future refactor that drops the
``project_id`` filter on the workspace lookup would silently let one
project freeze another project's document workspace into a publication
visible inside the requesting project.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.publishing.document_workspace import (
    DocumentWorkspacePublishAdapter,
)
from backend.core.publishing.service import publish
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.versions import snapshot_document_workspace
from backend.tests.unit.publishing.fixture_provenance import record_fixture_edit

pytestmark = pytest.mark.integration


def _seed_workspace(
    session: Session,
    project: Project,
    *,
    name: str = "Round 1",
    materialized_text: str = "Workspace body",
    legacy_blocknote_json: dict | None = None,
) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name=name,
        description="seeded for adapter test",
        content_format="blocknote_json",
        materialized_text=materialized_text,
        legacy_blocknote_json=legacy_blocknote_json or {"blocks": [{"type": "p", "text": "x"}]},
        # source_document_id intentionally None — the adapter must
        # tolerate workspaces created from scratch (no upstream corpus
        # row), and the payload's source-doc fields go to None.
    )
    session.add(workspace)
    session.flush()
    return workspace


def _record_workspace_edit(
    session: Session, project: Project, workspace: DocumentWorkspace
) -> None:
    record_fixture_edit(
        session,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE,
        asset_id=workspace.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def test_build_snapshot_happy_path(db_session: Session, project: Project) -> None:
    workspace = _seed_workspace(
        db_session,
        project,
        name="Trust Coding Round 1",
        materialized_text="Trust is built through small, repeated acts.",
        legacy_blocknote_json={"blocks": [{"type": "paragraph", "text": "Trust"}]},
    )

    adapter = DocumentWorkspacePublishAdapter()
    payload, source_name = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
    )

    assert source_name == "Trust Coding Round 1"
    assert payload["schema_version"] == 2
    assert payload["source_type"] == "document_workspace"
    assert payload["document_workspace_id"] == str(workspace.id)
    assert payload["project_id"] == str(project.id)
    assert payload["name"] == "Trust Coding Round 1"
    assert payload["description"] == "seeded for adapter test"
    assert payload["content_format"] == "blocknote_json"
    assert payload["materialized_text"] == "Trust is built through small, repeated acts."
    # Parallel emit under both keys for one release cycle.
    assert payload["legacy_blocknote_json"] == {"blocks": [{"type": "paragraph", "text": "Trust"}]}
    assert payload["materialized_json"] == {"blocks": [{"type": "paragraph", "text": "Trust"}]}
    assert payload["source_document_id"] is None
    assert payload["source_document_version_id"] is None
    # Pre-migration blocknote-only workspace has no blob — all four
    # docx fields surface as None. Citation consumers fall back to
    # ``materialized_text`` when ``blob_key`` is None.
    assert payload["blob_key"] is None
    assert payload["blob_etag"] is None
    assert payload["format"] is None
    assert payload["size_bytes"] is None
    # Timestamps round-trip as ISO strings (publish service serializes
    # the whole payload to JSON later, so adapters must avoid raw
    # datetimes).
    assert isinstance(payload["created_at"], str)
    assert isinstance(payload["updated_at"], str)
    datetime.fromisoformat(payload["created_at"])  # parses without raising
    datetime.fromisoformat(payload["updated_at"])


def test_build_snapshot_missing_workspace_raises(db_session: Session, project: Project) -> None:
    adapter = DocumentWorkspacePublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            uuid.uuid4(),
            project_id=project.id,
        )
    assert "not found" in str(exc.value).lower()


def test_build_snapshot_cross_project_raises(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Workspace exists, but ``project_id`` argument names a different
    project — must reject. Without this check, project A could freeze
    project B's document workspace into a publication recorded under
    project A."""
    other_project = Project(
        id=uuid.uuid4(),
        name="Other project",
        description=None,
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    workspace_b = _seed_workspace(db_session, other_project, name="Project B Workspace")

    adapter = DocumentWorkspacePublishAdapter()
    with pytest.raises(LookupError):
        adapter.build_snapshot(
            db_session,
            workspace_b.id,
            project_id=project.id,
        )


def test_build_snapshot_handles_empty_materialized_text(
    db_session: Session, project: Project
) -> None:
    """The column is non-nullable and defaults to ''. The adapter's
    ``materialized_text or ""`` guard handles the empty-string case
    here AND would handle any future migration that flips the column
    to nullable — JSON consumers should never see ``null`` for the
    extracted text. The non-null contract is enforced at the schema
    level (``Column(Text, nullable=False)`` on
    ``DocumentWorkspace.materialized_text``), so a NULL test would
    raise on flush rather than reach the adapter."""
    workspace = _seed_workspace(db_session, project)
    _record_workspace_edit(db_session, project, workspace)
    workspace.materialized_text = ""
    workspace.legacy_blocknote_json = {}
    db_session.flush()

    adapter = DocumentWorkspacePublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
    )
    assert payload["materialized_text"] == ""
    assert payload["legacy_blocknote_json"] == {}
    assert payload["materialized_json"] == {}


def test_build_snapshot_live_path_includes_blob_fields(
    db_session: Session, project: Project
) -> None:
    """Post-cutover, docx-backed workspaces have ``blob_key`` set. The
    payload must surface the four blob fields so a citation viewer can
    fetch the docx bytes directly — without them, viewers see only the
    cached ``materialized_text`` (lossy: no formatting, tables flattened,
    images dropped). Live path."""
    workspace = _seed_workspace(db_session, project)
    _record_workspace_edit(db_session, project, workspace)
    workspace.blob_key = f"document-workspaces/{workspace.id}/v3.docx"
    workspace.blob_etag = "etag-deadbeef"
    workspace.format = "docx"
    workspace.size_bytes = 12_345
    workspace.content_format = "docx"
    db_session.flush()

    adapter = DocumentWorkspacePublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
    )
    assert payload["blob_key"] == f"document-workspaces/{workspace.id}/v3.docx"
    assert payload["blob_etag"] == "etag-deadbeef"
    assert payload["format"] == "docx"
    assert payload["size_bytes"] == 12_345


def test_build_snapshot_version_path_pins_blob_fields_from_snapshot(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The pinned path MUST read blob fields from the snapshot dict, not
    the live workspace. Otherwise restoring a published citation would
    serve whatever bytes are currently live — defeating the freeze
    invariant. Take a snapshot, then mutate the live workspace's blob
    fields, then verify the published payload reflects the snapshot."""
    workspace = _seed_workspace(db_session, project, name="Frozen blob")
    _record_workspace_edit(db_session, project, workspace)
    workspace.blob_key = f"document-workspaces/{workspace.id}/v1.docx"
    workspace.blob_etag = "etag-v1"
    workspace.format = "docx"
    workspace.size_bytes = 1000
    workspace.content_format = "docx"
    db_session.flush()

    version = snapshot_document_workspace(
        db_session,
        workspace.id,
        label="freeze-at-v1",
        actor_id=admin_user.id,
    )

    _record_workspace_edit(db_session, project, workspace)
    workspace.blob_key = f"document-workspaces/{workspace.id}/v9.docx"
    workspace.blob_etag = "etag-v9"
    workspace.size_bytes = 9999
    db_session.flush()

    adapter = DocumentWorkspacePublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
        source_version_id=version.id,
    )
    assert payload["blob_key"] == f"document-workspaces/{workspace.id}/v1.docx"
    assert payload["blob_etag"] == "etag-v1"
    assert payload["format"] == "docx"
    assert payload["size_bytes"] == 1000


def test_build_snapshot_freezes_source_document_pin(db_session: Session, project: Project) -> None:
    """When the workspace was created from a corpus document, the
    payload pins the source-doc id. Later work will use this for
    citations that point back to the upstream row even after the
    workspace is renamed or deleted."""
    src_doc = Document(
        id=uuid.uuid4(),
        title="Source corpus document",
        source_path="/tmp/src.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
        kind="text",
        content_hash="hash-pin",
        chunk_count=1,
    )
    db_session.add(src_doc)
    db_session.flush()

    workspace = _seed_workspace(db_session, project)
    workspace.source_document_id = src_doc.id
    # source_document_version_id is FK-constrained against asset_versions
    # and not exercised here — its serialization path is structurally
    # identical to source_document_id (both are Optional[UUID] -> str|None
    # in the payload), so leaving it null still pins the contract.
    workspace.updated_at = datetime.now(timezone.utc)
    db_session.flush()

    adapter = DocumentWorkspacePublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
    )
    assert payload["source_document_id"] == str(src_doc.id)
    assert payload["source_document_version_id"] is None


# ---------------------------------------------------------------------------
# Version-pinned path
# ---------------------------------------------------------------------------


def test_build_snapshot_from_version_id_uses_frozen_state(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The whole point of the version-pinned path: a publication pinned to an old version
    must NOT reflect later edits to the live workspace. Edit the
    workspace after taking a snapshot, then publish from the snapshot
    — the payload's text + name must match the snapshot, not the
    current state."""
    workspace = _seed_workspace(
        db_session,
        project,
        name="Round 1",
        materialized_text="Original text.",
    )
    version = snapshot_document_workspace(
        db_session,
        workspace.id,
        label="round-1-checkpoint",
        actor_id=admin_user.id,
    )

    # Mutate the live workspace AFTER taking the snapshot.
    _record_workspace_edit(db_session, project, workspace)
    workspace.materialized_text = "Edited later — should not appear in pinned payload."
    workspace.name = "Round 1 (renamed)"
    workspace.updated_at = datetime.now(timezone.utc)
    db_session.flush()

    adapter = DocumentWorkspacePublishAdapter()
    payload, source_name = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
        source_version_id=version.id,
    )
    assert payload["materialized_text"] == "Original text."
    assert payload["name"] == "Round 1"
    assert source_name == "Round 1"

    pin = payload["version_pin"]
    assert pin is not None
    assert pin["asset_version_id"] == str(version.id)
    assert pin["version_number"] == version.version_number
    assert pin["label"] == "round-1-checkpoint"


def test_build_snapshot_live_path_records_no_version_pin(
    db_session: Session, project: Project
) -> None:
    """The live path emits ``version_pin: None`` so downstream readers
    can distinguish a live snapshot from a version-pinned one."""
    workspace = _seed_workspace(db_session, project)
    adapter = DocumentWorkspacePublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        workspace.id,
        project_id=project.id,
    )
    assert payload["version_pin"] is None


def test_build_snapshot_rejects_unknown_version_id(db_session: Session, project: Project) -> None:
    workspace = _seed_workspace(db_session, project)
    adapter = DocumentWorkspacePublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            workspace.id,
            project_id=project.id,
            source_version_id=uuid.uuid4(),
        )
    assert "not found" in str(exc.value).lower()


def test_build_snapshot_rejects_version_for_different_workspace(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A version belongs to one workspace. Trying to publish workspace
    A using workspace B's version row would silently let A inherit B's
    content. Reject."""
    workspace_a = _seed_workspace(db_session, project, name="A")
    workspace_b = _seed_workspace(db_session, project, name="B")
    version_b = snapshot_document_workspace(
        db_session, workspace_b.id, label="b-snap", actor_id=admin_user.id
    )

    adapter = DocumentWorkspacePublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            workspace_a.id,
            project_id=project.id,
            source_version_id=version_b.id,
        )
    assert "belongs to workspace" in str(exc.value)


# ---------------------------------------------------------------------------
# Service integration: publish() wires source_version_id end-to-end
# ---------------------------------------------------------------------------


def test_publish_with_source_version_id_pins_publication(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """End-to-end: pass ``source_version_id`` through ``publish()``
    and verify the resulting :class:`PublishedDataset` row has its
    ``pinned_asset_version_id`` set to that version, AND the payload
    reflects the snapshot's frozen content rather than the current
    workspace state."""
    workspace = _seed_workspace(
        db_session, project, name="Pinned", materialized_text="version-1 body"
    )
    version = snapshot_document_workspace(
        db_session,
        workspace.id,
        label="v1",
        actor_id=admin_user.id,
    )
    # Mutate live state — must not appear in the pinned publication.
    _record_workspace_edit(db_session, project, workspace)
    workspace.materialized_text = "version-2 body (post-snapshot)"
    workspace.name = "Pinned (renamed)"
    db_session.flush()

    pub = publish(
        db_session,
        project_id=project.id,
        source_type="document_workspace",
        source_id=workspace.id,
        user_id=admin_user.id,
        visibility="org",
        label="Smoke pin",
        source_version_id=version.id,
    )
    db_session.commit()

    assert pub.pinned_asset_version_id == version.id
    assert pub.pinned_asset_kind == "document_workspace"
    assert pub.payload["materialized_text"] == "version-1 body"
    assert pub.payload["name"] == "Pinned"
    assert pub.payload["version_pin"]["asset_version_id"] == str(version.id)
    # ``source_name_at_publish`` (the column on PublishedDataset) is
    # the second tuple element returned by build_snapshot — pinned
    # publications use the frozen name, not the live one.
    assert pub.source_name_at_publish == "Pinned"


def test_publish_without_source_version_id_records_fresh_snapshot(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Live-path publication still goes through the recorder and pins
    to a fresh AssetVersion. Verify the regression: a publication
    without ``source_version_id`` should still have a non-null
    ``pinned_asset_version_id`` (set by the recorder)."""
    workspace = _seed_workspace(db_session, project)
    pub = publish(
        db_session,
        project_id=project.id,
        source_type="document_workspace",
        source_id=workspace.id,
        user_id=admin_user.id,
        visibility="org",
        label="Live publish",
    )
    db_session.commit()

    assert pub.pinned_asset_version_id is not None
    assert pub.pinned_asset_kind == "document_workspace"
    assert pub.payload["version_pin"] is None  # adapter only emits this on the pinned path
