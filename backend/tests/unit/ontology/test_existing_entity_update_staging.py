"""Existing-entity reruns reuse narrow, rollback-safe PostgreSQL staging."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend.modules.ontology.source_writeback.holds import HELD_OUT_STAGED_SQL
from backend.modules.ontology.tabular_mapping.materialization import existing_entity_updates

pytestmark = pytest.mark.unit


def test_scratch_tables_are_created_once_per_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MagicMock()
    connection.invalidated = False
    connection.closed = False
    connection.info = {}
    session = MagicMock()
    session.connection.return_value = connection
    listeners: dict[str, object] = {}

    monkeypatch.setattr(
        existing_entity_updates.event,
        "listen",
        lambda _target, name, callback: listeners.setdefault(name, callback),
    )
    monkeypatch.setattr(existing_entity_updates.event, "contains", lambda *_args: False)

    existing_entity_updates._ensure_scratch_tables(session)
    assert session.execute.call_count == 2
    assert connection.info[existing_entity_updates._SCRATCH_STATE_KEY] == "pending"
    existing_entity_updates._ensure_scratch_tables(session)
    assert session.execute.call_count == 2

    listeners["commit"](connection)  # type: ignore[operator]
    existing_entity_updates._ensure_scratch_tables(session)

    assert session.execute.call_count == 2
    assert connection.info[existing_entity_updates._SCRATCH_STATE_KEY] == "ready"


def test_rolled_back_creation_is_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = MagicMock()
    connection.invalidated = False
    connection.closed = False
    connection.info = {}
    session = MagicMock()
    session.connection.return_value = connection
    listeners: dict[str, object] = {}

    monkeypatch.setattr(
        existing_entity_updates.event,
        "listen",
        lambda _target, name, callback: listeners.setdefault(name, callback),
    )
    monkeypatch.setattr(existing_entity_updates.event, "contains", lambda *_args: False)

    existing_entity_updates._ensure_scratch_tables(session)
    listeners["rollback"](connection)  # type: ignore[operator]
    existing_entity_updates._ensure_scratch_tables(session)

    assert session.execute.call_count == 4


def test_rollback_keeps_committed_scratch_ready() -> None:
    connection = MagicMock()
    connection.invalidated = False
    connection.closed = False
    connection.info = {existing_entity_updates._SCRATCH_STATE_KEY: "ready"}

    existing_entity_updates._forget_rolled_back_scratch(connection)

    assert connection.info[existing_entity_updates._SCRATCH_STATE_KEY] == "ready"


def test_existing_scratch_hooks_are_not_reattached(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = MagicMock()
    connection.invalidated = False
    connection.closed = False
    monkeypatch.setattr(existing_entity_updates.event, "contains", lambda *_args: True)
    listen = MagicMock()
    monkeypatch.setattr(existing_entity_updates.event, "listen", listen)

    existing_entity_updates._ensure_scratch_hooks(connection)

    listen.assert_not_called()


def test_change_masks_write_each_changed_row_once() -> None:
    statement = existing_entity_updates._update_statement("NULL", "jsonb")

    assert statement.count("updated_at = staged.updated_at") == 7
    assert statement.count("canonical_name = staged.canonical_name") == 4
    assert statement.count("properties = CAST") == 4
    assert statement.count("source_mapping_id = staged.source_mapping_id") == 4
    assert "name_changed IS FALSE" in statement
    assert "properties_changed IS FALSE" in statement
    assert statement.count("audit_changed IS TRUE") == 4
    assert "staged.id IN :ids" not in statement
    assert "project_branch_id IS NOT DISTINCT FROM staged.project_branch_id" in statement


def test_diff_uses_native_jsonb_delta_without_property_row_expansion() -> None:
    statement = existing_entity_updates._diff_statement("NULL")

    # Only the entity's held Lodge edits are listed, never its mapped properties.
    assert HELD_OUT_STAGED_SQL in statement
    assert "jsonb_each" not in statement.replace(HELD_OUT_STAGED_SQL, "staged.properties")
    assert "#- '{_tabular,source_transaction_id}'" in statement
    assert "||" in statement
    assert statement.count("entity.entity_type IS DISTINCT FROM staged.entity_type") == 1
    assert "CROSS JOIN LATERAL" in statement
    assert "OFFSET 0" in statement
    # The executor must not fan one entity out to one row per mapped property.
    # A second merge remains conditional so only changed rows retain the
    # merged JSON document for the physical UPDATE.
    assert "CASE WHEN delta.properties_changed" in statement


def test_stage_schema_excludes_unread_entity_columns() -> None:
    assert set(existing_entity_updates._STAGE_COLUMNS) == {
        "id",
        "project_id",
        "tenant_id",
        "updated_at",
        "entity_type",
        "canonical_name",
        "properties",
        "context_summary",
        "source_mapping_id",
        "source_identity_key",
        "projection_run_id",
        "source_asset_kind",
        "source_asset_id",
        "source_materialization_id",
        "source_locator",
        "output_locator",
        "projector_id",
        "write_scope",
        "confidence",
        "review_status",
        "project_branch_id",
    }
    assert {
        "created_at",
        "archived_at",
        "aliases",
        "mention_count",
        "source_documents",
    }.isdisjoint(existing_entity_updates._STAGE_COLUMNS)
