"""Tests for the reextract worker.

The worker logic is straightforward: load workspace → fetch blob →
call UNO extract_text → hash + compare → update + emit event if
changed. Tests exercise:

  - Idempotency on hash match (the cache stays current after the
    migration script seeds it; opening a doc in Collabora without
    editing fires a save event that re-runs extraction with the
    same content; the worker must no-op).
  - Update path: when the content has changed, materialized_text and
    materialized_text_hash advance, materialized_text_indexed_hash is
    cleared, and a domain event lands so the indexer picks it up.
  - Defensive skips: workspace missing, workspace without blob_key,
    invalid UUID.
  - Sidecar failure modes don't crash the worker (dramatiq retries
    handle it).

The worker runs in its own process in prod, with its own engine.
Tests inject the test engine + session via monkeypatching ``_get_engine``.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

import backend.workers.documents.workspace_reextract as reextract_mod
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.usefixtures("async_redis")


_DOCX = b"PK\x03\x04fake-docx-blob"


def _seed_workspace_with_blob(
    db_session: Session,
    project: Project,
    *,
    cached_text: str = "",
    cached_hash: str | None = None,
) -> DocumentWorkspace:
    """Workspace with a blob already in object storage. ``cached_text``
    seeds the existing materialized_text (the prior cache state); the
    test asserts whether the worker advanced it or no-op'd."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="docx workspace",
        materialized_text=cached_text,
        materialized_text_hash=cached_hash,
        legacy_blocknote_json={},
        settings_json={},
    )
    workspace.blob_key = f"document-workspaces/{workspace.id}/v1.docx"
    workspace.blob_etag = "etag-1"
    workspace.format = "docx"
    workspace.size_bytes = len(_DOCX)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    get_object_storage().put(
        workspace.blob_key,  # type: ignore[arg-type]
        _DOCX,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    return workspace


@pytest.fixture
def _point_worker_at_test_db(monkeypatch, engine: Engine):
    """The worker opens its own engine via _get_engine(). Tests point
    it at the savepoint-wrapped test engine so its session can see
    seeded rows."""
    monkeypatch.setattr(reextract_mod, "_get_engine", lambda: engine)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Happy path: content changed → cache advances + event emitted
# ---------------------------------------------------------------------------


def test_reextract_updates_cache_when_content_changed(
    db_session: Session, project: Project, _point_worker_at_test_db, monkeypatch
) -> None:
    workspace = _seed_workspace_with_blob(
        db_session, project, cached_text="stale text", cached_hash=_hash("stale text")
    )
    new_text = "fresh content extracted from the docx"
    monkeypatch.setattr(
        reextract_mod.uno_client,
        "extract_text",
        lambda _bytes: {"text": new_text, "paragraphs": []},
    )

    # Invoke the actor function body directly; dramatiq's send() path
    # is exercised in the enqueue tests below.
    reextract_mod._reextract_with_session(db_session, workspace.id)

    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.materialized_text == new_text
    assert refreshed.materialized_text_hash == _hash(new_text)
    assert refreshed.materialized_text_indexed_hash is None

    # Domain event landed so the indexer CDC sweep will re-chunk.
    events = db_session.scalars(
        select(DomainEvent)
        .where(DomainEvent.asset_id == workspace.id)
        .where(DomainEvent.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value)
    ).all()
    assert any(e.verb == "document_workspace.update" for e in events)
    update_event = next(e for e in events if e.verb == "document_workspace.update")
    assert update_event.payload["source"] == "reextract"
    assert update_event.payload["text_length"] == len(new_text)


# ---------------------------------------------------------------------------
# Idempotency: hash match → no-op
# ---------------------------------------------------------------------------


def test_reextract_no_op_when_hash_matches(
    db_session: Session, project: Project, _point_worker_at_test_db, monkeypatch
) -> None:
    """Common case: Collabora autosave fires every few keystrokes;
    most saves are tiny edits that hash to the same materialized_text
    as the prior save. The worker must skip the update + event."""
    cached_text = "unchanged body text"
    workspace = _seed_workspace_with_blob(
        db_session,
        project,
        cached_text=cached_text,
        cached_hash=_hash(cached_text),
    )
    monkeypatch.setattr(
        reextract_mod.uno_client,
        "extract_text",
        lambda _bytes: {"text": cached_text, "paragraphs": []},
    )

    reextract_mod._reextract_with_session(db_session, workspace.id)

    db_session.expire_all()
    # Cache unchanged.
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.materialized_text == cached_text
    assert refreshed.materialized_text_hash == _hash(cached_text)

    # No update event emitted.
    events = db_session.scalars(
        select(DomainEvent)
        .where(DomainEvent.asset_id == workspace.id)
        .where(DomainEvent.verb == "document_workspace.update")
    ).all()
    assert events == []


# ---------------------------------------------------------------------------
# Defensive skips
# ---------------------------------------------------------------------------


def test_reextract_skips_workspace_without_blob_key(
    db_session: Session, project: Project, _point_worker_at_test_db, monkeypatch
) -> None:
    """A pre-migration BlockNote workspace shouldn't trigger UNO calls
    — the worker should bail before fetching anything."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="blocknote-era workspace",
        materialized_text="legacy body",
        legacy_blocknote_json={},
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()

    uno_called = {"any": False}

    def _fail(*_a: Any, **_kw: Any) -> Any:
        uno_called["any"] = True
        raise AssertionError("UNO must not be called for blob-less workspace")

    monkeypatch.setattr(reextract_mod.uno_client, "extract_text", _fail)
    reextract_mod._reextract_with_session(db_session, workspace.id)
    assert uno_called["any"] is False


def test_reextract_skips_missing_workspace(db_session: Session, monkeypatch) -> None:
    """A reextract for a workspace that was deleted between enqueue
    and execution should be a clean no-op, not a crash."""

    def _fail(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("UNO must not be called for missing workspace")

    monkeypatch.setattr(reextract_mod.uno_client, "extract_text", _fail)
    reextract_mod._reextract_with_session(db_session, uuid.uuid4())


def test_reextract_actor_handles_invalid_uuid() -> None:
    """The dramatiq actor wrapper validates the workspace_id arg
    before opening any session. A bad UUID must not crash the worker."""
    reextract_mod.reextract_workspace_text.fn("not-a-uuid")


def test_reextract_actor_restores_the_recorded_branch(
    _point_worker_at_test_db,
    monkeypatch,
) -> None:
    branch_id = uuid.uuid4()
    observed: list[uuid.UUID | None] = []
    monkeypatch.setattr(
        reextract_mod,
        "_reextract_with_session",
        lambda _session, _wid: observed.append(current_project_branch_id()),
    )

    with selected_branch_scope(branch_id):
        reextract_mod.reextract_workspace_text.fn(str(uuid.uuid4()), str(branch_id))

    assert observed == [branch_id]


# ---------------------------------------------------------------------------
# Sidecar failure modes
# ---------------------------------------------------------------------------


def test_reextract_propagates_uno_unavailable_for_dramatiq_retry(
    db_session: Session, project: Project, _point_worker_at_test_db, monkeypatch
) -> None:
    """When UNO is down, the worker must raise so dramatiq retries with
    backoff. Swallowing the error would silently leave the cache stale."""
    workspace = _seed_workspace_with_blob(db_session, project)

    def _unavailable(*_a: Any, **_kw: Any) -> Any:
        raise reextract_mod.uno_client.UnoSidecarUnavailable("sidecar down")

    monkeypatch.setattr(reextract_mod.uno_client, "extract_text", _unavailable)
    with pytest.raises(reextract_mod.uno_client.UnoSidecarUnavailable):
        reextract_mod._reextract_with_session(db_session, workspace.id)

    db_session.expire_all()
    # Workspace cache untouched.
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.materialized_text == ""


def test_reextract_propagates_uno_sidecar_error(
    db_session: Session, project: Project, _point_worker_at_test_db, monkeypatch
) -> None:
    workspace = _seed_workspace_with_blob(db_session, project)

    def _err(*_a: Any, **_kw: Any) -> Any:
        raise reextract_mod.uno_client.UnoSidecarError(500, "soffice crashed")

    monkeypatch.setattr(reextract_mod.uno_client, "extract_text", _err)
    with pytest.raises(reextract_mod.uno_client.UnoSidecarError):
        reextract_mod._reextract_with_session(db_session, workspace.id)


# ---------------------------------------------------------------------------
# Enqueue helper
# ---------------------------------------------------------------------------


def test_enqueue_reextract_calls_actor_send(monkeypatch) -> None:
    """The helper imports the actor lazily and calls .send() with the
    workspace_id stringified. Tests that the import-and-send wiring
    is correct."""
    from backend.modules.document_workspaces.reextract import enqueue_reextract

    sent_with: dict[str, str | None] = {}

    class _FakeActor:
        @staticmethod
        def send(workspace_id: str, project_branch_id: str | None) -> None:
            sent_with["arg"] = workspace_id
            sent_with["project_branch_id"] = project_branch_id

    # Replace the module-level actor with a fake. Note: importlib
    # gymnastics aren't needed because the helper's `from ... import` is
    # inside the function body — it re-runs on every call.
    import backend.workers.documents.workspace_reextract as actor_mod

    monkeypatch.setattr(actor_mod, "reextract_workspace_text", _FakeActor)

    workspace_id = uuid.uuid4()
    enqueue_reextract(workspace_id)
    assert sent_with["arg"] == str(workspace_id)
    assert sent_with["project_branch_id"] is None

    branch_id = uuid.uuid4()
    with selected_branch_scope(branch_id):
        enqueue_reextract(workspace_id)
    assert sent_with["project_branch_id"] == str(branch_id)


def test_enqueue_reextract_raises_on_broker_failure(monkeypatch) -> None:
    """A broken broker must surface so callers do not report clean success."""
    import backend.modules.document_workspaces.reextract as helper_mod

    class _FailingActor:
        @staticmethod
        def send(_workspace_id: str, _project_branch_id: str | None) -> None:
            raise RuntimeError("redis unreachable")

    import backend.workers.documents.workspace_reextract as actor_mod

    monkeypatch.setattr(actor_mod, "reextract_workspace_text", _FailingActor)

    with pytest.raises(RuntimeError, match="redis unreachable"):
        helper_mod.enqueue_reextract(uuid.uuid4())
