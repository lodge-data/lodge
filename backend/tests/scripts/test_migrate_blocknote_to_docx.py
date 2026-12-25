"""Tests for the one-shot BlockNote → docx migration script.

Coverage focuses on the per-workspace state machine: which workspaces
get picked up, which conversion route is used, what happens when
pandoc fails, how re-runs behave on already-migrated rows. The
pandoc invocation itself is monkeypatched so the suite stays fast
and doesn't depend on the pandoc binary in the test container.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

import backend.scripts.ops.migrate_blocknote_to_docx as migration
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.documents.workspace_migrations import DocumentWorkspaceMigrationState
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.usefixtures("async_redis")


_FAKE_DOCX = b"PK\x03\x04fake-pandoc-output"


def _seed_blocknote_workspace(
    db_session: Session,
    project: Project,
    *,
    text: str = "# Hello\n\nLegacy BlockNote body.",
    source_document_id: uuid.UUID | None = None,
) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Memo",
        materialized_text=text,
        legacy_blocknote_json={},
        settings_json={},
        source_document_id=source_document_id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _seed_already_migrated_workspace(db_session: Session, project: Project) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Already migrated",
        materialized_text="",
        legacy_blocknote_json={},
        settings_json={},
        blob_key=f"document-workspaces/{uuid.uuid4()}/v1.docx",
        blob_etag="prior-etag",
        format="docx",
        size_bytes=100,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


@pytest.fixture(autouse=True)
def _stub_pandoc(monkeypatch):
    """Replace the pandoc subprocess with a deterministic fake. Tests
    that want pandoc to fail override this with their own stub. Saves
    every test ~200ms (real pandoc takes about that long even on a
    trivial input) and removes the binary as a test dependency."""
    monkeypatch.setattr(migration, "pandoc_md_to_docx", lambda _md: _FAKE_DOCX)


# ---------------------------------------------------------------------------
# Pandoc path
# ---------------------------------------------------------------------------


def test_migration_script_module_imports_fk_targets() -> None:
    """Regression for an import bug: the script's module-level
    imports MUST include every FK target on DocumentWorkspace, or
    SQLAlchemy's metadata registry can't resolve the FKs at flush time
    and every row fails with "Foreign key associated with column
    'document_workspaces.project_id' could not find table 'projects'".

    The dry-run path masked this in the test suite (dry-run skips
    session.flush()); the real run path failed on every workspace
    unless a python -c wrapper preloaded the missing modules. This test asserts the imports are
    present so the bug can't reappear.
    """
    import importlib
    import sys

    # Re-import the script's module fresh to verify the FK-target
    # modules land in sys.modules as a side-effect.
    importlib.reload(migration)
    for module_name in (
        "backend.models.projects.projects",
        "backend.models.access.users",
        "backend.models.assets.versions",
    ):
        assert module_name in sys.modules, (
            f"{module_name} must be imported by the migration script so "
            f"SQLAlchemy can resolve the DocumentWorkspace FK to its target "
            f"table when persist_new_docx_revision calls session.flush()."
        )


def test_migrates_blocknote_workspace_via_pandoc(db_session: Session, project: Project) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    outcomes = migration.run(session=db_session)
    assert len(outcomes) == 1
    assert outcomes[0].status == "succeeded"
    assert outcomes[0].path == "pandoc"

    # Workspace columns advanced.
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.blob_key is not None
    assert refreshed.blob_etag is not None
    assert refreshed.format == "docx"
    assert refreshed.size_bytes == len(_FAKE_DOCX)

    # Blob is in object storage.
    assert get_object_storage().get(refreshed.blob_key) == _FAKE_DOCX

    # State row recorded.
    state = db_session.get(DocumentWorkspaceMigrationState, workspace.id)
    assert state is not None
    assert state.status == "succeeded"
    assert state.path == "pandoc"
    assert state.succeeded_at is not None
    assert state.error is None


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def test_rerun_skips_already_migrated_workspaces(db_session: Session, project: Project) -> None:
    _seed_already_migrated_workspace(db_session, project)
    outcomes = migration.run(session=db_session)
    # ``run()`` queried only workspaces with blob_key=NULL, so the
    # already-migrated row isn't even in the iteration set.
    assert all(o.status != "succeeded" for o in outcomes)
    assert all(o.status != "failed" for o in outcomes)


def test_second_run_after_success_is_a_no_op(db_session: Session, project: Project) -> None:
    _seed_blocknote_workspace(db_session, project)
    first = migration.run(session=db_session)
    assert first[0].status == "succeeded"
    second = migration.run(session=db_session)
    assert second == []  # No more rows with blob_key=NULL.


# ---------------------------------------------------------------------------
# Failure path
# ---------------------------------------------------------------------------


def test_pandoc_failure_marks_state_failed_and_continues(
    db_session: Session, project: Project, monkeypatch
) -> None:
    """If pandoc explodes on workspace A, the script should record the
    failure on A's state row, leave A's blob_key=NULL, and continue to
    workspace B without aborting the whole run."""

    workspace_a = _seed_blocknote_workspace(db_session, project, text="ok")
    workspace_b = _seed_blocknote_workspace(db_session, project, text="ok too")

    def _selective_fail(markdown: str) -> bytes:
        # Workspaces preserve insertion order via created_at; the
        # script iterates oldest-first. workspace_a was inserted first.
        if "ok" == markdown:
            raise RuntimeError("synthetic pandoc failure on A")
        return _FAKE_DOCX

    monkeypatch.setattr(migration, "pandoc_md_to_docx", _selective_fail)

    outcomes = migration.run(session=db_session)
    statuses = {str(o.workspace_id): o.status for o in outcomes}
    assert statuses[str(workspace_a.id)] == "failed"
    assert statuses[str(workspace_b.id)] == "succeeded"

    db_session.expire_all()
    state_a = db_session.get(DocumentWorkspaceMigrationState, workspace_a.id)
    assert state_a is not None
    assert state_a.status == "failed"
    assert "synthetic pandoc failure" in (state_a.error or "")
    assert db_session.get(DocumentWorkspace, workspace_a.id).blob_key is None

    state_b = db_session.get(DocumentWorkspaceMigrationState, workspace_b.id)
    assert state_b is not None
    assert state_b.status == "succeeded"


def test_failed_workspace_retried_on_next_run(
    db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    monkeypatch.setattr(
        migration,
        "pandoc_md_to_docx",
        lambda _md: (_ for _ in ()).throw(RuntimeError("first run boom")),
    )
    first = migration.run(session=db_session)
    assert first[0].status == "failed"

    # Second run: pandoc works now.
    monkeypatch.setattr(migration, "pandoc_md_to_docx", lambda _md: _FAKE_DOCX)
    second = migration.run(session=db_session)
    assert second[0].status == "succeeded"
    db_session.expire_all()
    state = db_session.get(DocumentWorkspaceMigrationState, workspace.id)
    assert state.status == "succeeded"
    assert state.error is None  # Previous error cleared on retry.


# ---------------------------------------------------------------------------
# Source-bytes fast path
# ---------------------------------------------------------------------------


def test_source_bytes_path_when_source_is_docx(
    db_session: Session, project: Project, monkeypatch
) -> None:
    """If the workspace forked from a docx-typed source Document with
    its original bytes in object storage, copy those bytes verbatim
    instead of pandoc-converting the markdown."""
    docx_source_bytes = b"PK\x03\x04original-docx-bytes"
    source = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="Original Report",
        source_path="reports/original.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        original_blob_key=f"documents/{uuid.uuid4()}/original.docx",
    )
    db_session.add(source)
    db_session.commit()
    get_object_storage().put(
        source.original_blob_key,  # type: ignore[arg-type]
        docx_source_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    workspace = _seed_blocknote_workspace(db_session, project, source_document_id=source.id)

    # Pandoc should NOT be called when the fast path matches.
    pandoc_called = {"any": False}

    def _fail(*_args, **_kwargs):
        pandoc_called["any"] = True
        raise AssertionError("pandoc must not be invoked when source is docx")

    monkeypatch.setattr(migration, "pandoc_md_to_docx", _fail)

    outcomes = migration.run(session=db_session)
    assert outcomes[0].status == "succeeded"
    assert outcomes[0].path == "source_bytes"
    assert pandoc_called["any"] is False

    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert get_object_storage().get(refreshed.blob_key) == docx_source_bytes


def test_source_bytes_path_falls_through_when_source_is_not_docx(
    db_session: Session, project: Project
) -> None:
    """A workspace forked from a PDF source should NOT use the source-
    bytes path — pandoc the markdown instead."""
    source = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="PDF Source",
        source_path="reports/pdf.pdf",
        mime_type="application/pdf",
        original_blob_key=f"documents/{uuid.uuid4()}/original.pdf",
    )
    db_session.add(source)
    db_session.commit()
    _seed_blocknote_workspace(db_session, project, source_document_id=source.id)

    outcomes = migration.run(session=db_session)
    assert outcomes[0].status == "succeeded"
    assert outcomes[0].path == "pandoc"


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------


def test_dry_run_does_not_write_blob_or_advance_workspace(
    db_session: Session, project: Project
) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    outcomes = migration.run(session=db_session, dry_run=True)
    assert outcomes[0].status == "dry_run"
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.blob_key is None
    assert refreshed.blob_etag is None


# ---------------------------------------------------------------------------
# Targeted run
# ---------------------------------------------------------------------------


def test_workspace_id_filter_runs_only_one_workspace(db_session: Session, project: Project) -> None:
    workspace_a = _seed_blocknote_workspace(db_session, project, text="a")
    _seed_blocknote_workspace(db_session, project, text="b")
    outcomes = migration.run(session=db_session, workspace_id=workspace_a.id)
    assert len(outcomes) == 1
    assert outcomes[0].workspace_id == workspace_a.id
    assert outcomes[0].status == "succeeded"


def test_limit_caps_iteration(db_session: Session, project: Project) -> None:
    _seed_blocknote_workspace(db_session, project, text="a")
    _seed_blocknote_workspace(db_session, project, text="b")
    _seed_blocknote_workspace(db_session, project, text="c")
    outcomes = migration.run(session=db_session, limit=2)
    assert len(outcomes) == 2


# ---------------------------------------------------------------------------
# Collab document cleanup
# ---------------------------------------------------------------------------


def test_orphan_collab_documents_are_deleted_after_full_run(
    db_session: Session, project: Project
) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        asset_id=workspace.id,
        doc_key="document",
        hocuspocus_name="legacy:doc",
        content_format="yjs",
        materialized_text="",
        legacy_blocknote_json={},
    )
    db_session.add(collab)
    db_session.commit()

    migration.run(session=db_session)

    db_session.expire_all()
    remaining = db_session.scalars(
        select(CollabDocument).where(
            CollabDocument.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
        )
    ).all()
    assert remaining == []


def test_cleanup_skipped_on_targeted_run(db_session: Session, project: Project) -> None:
    """Cleanup is a global step — running ``--workspace-id`` shouldn't
    delete other workspaces' realtime sessions."""
    workspace = _seed_blocknote_workspace(db_session, project)
    other = _seed_blocknote_workspace(db_session, project)
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        asset_id=other.id,
        doc_key="document",
        hocuspocus_name="legacy:doc",
        content_format="yjs",
        materialized_text="",
        legacy_blocknote_json={},
    )
    db_session.add(collab)
    db_session.commit()

    migration.run(session=db_session, workspace_id=workspace.id)

    db_session.expire_all()
    remaining = db_session.scalars(
        select(CollabDocument).where(
            CollabDocument.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
        )
    ).all()
    assert len(remaining) == 1
