"""Identifier-claim persistence acquires ownership once at the write boundary."""

from __future__ import annotations

import inspect
import uuid
from unittest.mock import MagicMock

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.identifiers import cleanup, persistence
from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def _claim_value(*, project_id: uuid.UUID, entity_id: uuid.UUID) -> dict:
    return {
        "id": uuid.uuid4(),
        "tenant_id": None,
        "project_id": project_id,
        "project_branch_id": None,
        "entity_id": entity_id,
        "namespace_name": "test_id",
        "normalized_value": str(entity_id),
        "source_asset_kind": "datatable",
        "source_asset_id": uuid.uuid4(),
        "source_locator": {"row_key": str(entity_id)},
        "metadata_json": {"mapping_id": "test", "source_column": "id"},
    }


def test_standalone_batches_lock_without_project_wide_cleanup(monkeypatch) -> None:
    session = MagicMock()
    project_id = uuid.uuid4()
    scopes: list[set] = []
    copied: list[int] = []
    project_cleanups: list[bool] = []
    monkeypatch.setattr(
        persistence,
        "acquire_identifier_claim_scope_locks",
        lambda _session, acquired: scopes.append(set(acquired)),
    )
    monkeypatch.setattr(
        persistence,
        "copy_insert_values",
        lambda _session, *, table, values: copied.append(len(values)),
    )
    monkeypatch.setattr(
        persistence,
        "revoke_superseded_source_defined_identifier_claims",
        lambda *_args, **_kwargs: 0,
    )
    monkeypatch.setattr(
        cleanup,
        "revoke_unlocated_shadow_identifier_claims_for_project",
        lambda *_args, **_kwargs: project_cleanups.append(True),
    )

    for _ in range(2):
        persistence.persist_identifier_claim_values(
            session,
            [_claim_value(project_id=project_id, entity_id=uuid.uuid4())],
        )

    assert scopes == [{(None, project_id, None)}, {(None, project_id, None)}]
    assert copied == [1, 1]
    assert project_cleanups == []


def test_materialization_acquires_union_lock_before_first_write(monkeypatch) -> None:
    session = MagicMock()
    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    entity = Entity(
        project_id=project_id,
        project_branch_id=branch_id,
        entity_type="game",
        canonical_name="Game",
        properties={},
    )
    claim = _claim_value(project_id=project_id, entity_id=entity.id)
    events: list[tuple[str, object]] = []
    monkeypatch.setattr(
        inserts,
        "acquire_identifier_claim_scope_locks",
        lambda _session, scopes: events.append(("lock", set(scopes))),
    )
    monkeypatch.setattr(
        inserts,
        "persist_new_tabular_entities",
        lambda *_args, **_kwargs: events.append(("entities", None)),
    )
    monkeypatch.setattr(
        inserts,
        "persist_materialization_identifier_claims",
        lambda *_args, **_kwargs: events.append(("claims", None)),
    )

    inserts.persist_materialized_row_inserts(
        session,
        MaterializedRows(
            pending_new_entities=[entity],
            pending_identifier_claim_values=[claim],
        ),
    )

    assert events[0] == (
        "lock",
        {(None, project_id, None), (None, project_id, branch_id)},
    )
    assert [event[0] for event in events].count("lock") == 1
    assert [event[0] for event in events].index("lock") < [event[0] for event in events].index(
        "entities"
    )
    assert [event[0] for event in events].index("entities") < [event[0] for event in events].index(
        "claims"
    )


def test_owned_persistence_is_only_called_from_materialization_boundary() -> None:
    source = open(inserts.__file__, encoding="utf-8").read()
    assert source.count("persist_materialization_identifier_claims(") == 1
    wrapper = inspect.getsource(persistence.persist_materialization_identifier_claims)
    assert wrapper.count("_persist_identifier_claim_values_owned(") == 1


def test_postgres_claim_merge_uses_reusable_copy_stage_without_inline_json() -> None:
    source = inspect.getsource(persistence._merge_staged_claims)

    assert "CREATE TEMP" not in source
    assert "DROP TABLE" not in source
    assert "replace_reusable_copy_stage" in source
    assert "IS DISTINCT FROM" in source
    assert "JOIN matched ON matched.claim_id = claim.id" in source
    assert "jsonb_populate_recordset" not in source
