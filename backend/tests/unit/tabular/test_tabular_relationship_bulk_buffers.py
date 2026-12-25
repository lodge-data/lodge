from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import make_transient_to_detached

import backend.modules.ontology.tabular_mapping.materialization.relationship_buffers as buffers
import backend.modules.ontology.tabular_mapping.materialization.relationships as relationship_writes
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization import (
    entity_contribution_writes as contribution_writes,
)


def test_entity_tabular_contribution_copy_columns_match_model() -> None:
    assert contribution_writes._INSERT_COLUMNS == tuple(
        column.name for column in EntityTabularContribution.__table__.columns
    )


def test_relationship_copy_columns_match_model() -> None:
    # A model column missing from this tuple is silently dropped by COPY --
    # join-row valid time was lost exactly this way (valid_from/valid_to were
    # buffered but never persisted on the bulk path).
    # A database trigger stamps the two endpoint projects, so no writer sends them.
    stamped = {"from_entity_project_id", "to_entity_project_id"}
    assert (
        set(buffers._RELATIONSHIP_INSERT_COLUMNS)
        == {column.name for column in EntityRelationship.__table__.columns} - stamped
    )


def test_relationship_contribution_copy_columns_match_model() -> None:
    assert set(buffers._RELATIONSHIP_CONTRIBUTION_INSERT_COLUMNS) == {
        column.name for column in OntologyRelationshipContribution.__table__.columns
    }


def test_valid_time_survives_the_relationship_buffer() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    edge = buffers.PendingTabularRelationship(
        id=uuid.uuid4(),
        created_at=now,
        updated_at=now,
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="rostered_for",
        properties={"_tabular": {"mapping_id": "m"}},
        projection_values={},
        valid_from=datetime(1998, 1, 1, tzinfo=UTC),
        valid_to=datetime(2009, 12, 31, tzinfo=UTC),
    )
    values: list[dict[str, Any]] = []
    buffers.append_relationship_insert_value(values, edge)
    dropped = set(values[0]) - set(buffers._RELATIONSHIP_INSERT_COLUMNS)
    assert not dropped, f"buffered fields {sorted(dropped)} would be dropped by COPY"
    assert values[0]["valid_from"] == edge.valid_from
    assert values[0]["valid_to"] == edge.valid_to


def test_persist_entity_tabular_contribution_values_uses_copy_staged_delta_upsert(
    monkeypatch: Any,
) -> None:
    contribution_id = uuid.uuid4()
    now = datetime(2026, 6, 8, 12, 0, tzinfo=UTC)
    project_id = uuid.uuid4()
    row = {
        "tenant_id": None,
        "created_at": now,
        "updated_at": now,
        "id": contribution_id,
        "project_id": project_id,
        "datatable_id": uuid.uuid4(),
        "mapping_id": uuid.uuid4(),
        "materialization_run_id": uuid.uuid4(),
        "entity_id": uuid.uuid4(),
        "relationship_id": None,
        "source_transaction_id": uuid.uuid4(),
        "row_key": "row-1",
        "relationship_key": None,
        "source_columns": {"trial_id": "NCT000001", "title": "Example"},
        "identity_values": {"nct_id": "NCT000001"},
        "error": None,
        "projection_run_id": uuid.uuid4(),
        "source_asset_kind": "datatable",
        "source_asset_id": uuid.uuid4(),
        "source_materialization_id": uuid.uuid4(),
        "source_locator": {"row_key": "row-1", "columns": ["trial_id"]},
        "output_locator": {"entity_id": str(contribution_id)},
        "projector_id": "tabular.test",
        "write_scope": "materialization:test",
        "confidence": 0.97,
        "review_status": "accepted",
    }
    session = _Session(dialect_name="postgresql")
    staged: list[dict[str, Any]] = []
    cleared: list[str] = []
    monkeypatch.setattr(
        contribution_writes,
        "replace_reusable_copy_stage",
        lambda _session, **kwargs: staged.extend(kwargs["rows"]),
    )
    monkeypatch.setattr(
        contribution_writes,
        "clear_reusable_copy_stage",
        lambda _session, table: cleared.append(table),
    )

    contribution_writes.persist_entity_tabular_contribution_values(session, [row])

    assert len(session.executed) == 1
    statement, _params = session.executed[0]
    sql = str(statement)
    assert "ON CONFLICT (id) DO UPDATE" in sql
    assert "IS DISTINCT FROM" in sql
    assert "source_transaction_id IS NOT NULL" not in sql
    assert "source_transaction_id" in sql
    assert "jsonb_populate_recordset" not in sql
    assert staged == [row]
    assert cleared == [contribution_writes._STAGE_TABLE]


def test_relationship_copy_records_branch_changes_in_one_bulk_call(
    monkeypatch: Any,
) -> None:
    copied: list[dict[str, Any]] = []
    recorded: list[dict[str, Any]] = []

    def fake_copy_insert_mapping_rows(session: Any, **kwargs: Any) -> int:
        rows = list(kwargs["rows"])
        copied.extend(rows)
        return len(rows)

    def fake_record_created_branch_changes(session: Any, **kwargs: Any) -> int:
        kwargs["session"] = session
        recorded.append(kwargs)
        return len(kwargs["rows"])

    monkeypatch.setattr(buffers, "copy_insert_mapping_rows", fake_copy_insert_mapping_rows)
    monkeypatch.setattr(
        "backend.modules.project_branches.created_changes.record_created_branch_changes",
        fake_record_created_branch_changes,
    )
    now = datetime(2026, 8, 31, tzinfo=UTC)
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    relationships = [
        {
            "id": uuid.uuid4(),
            "created_at": now,
            "updated_at": now,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": branch_id,
            "from_entity_id": uuid.uuid4(),
            "to_entity_id": uuid.uuid4(),
            "relationship_type": "played_at",
            "properties": {},
            "valid_from": None,
            "valid_to": None,
            "source_chunk_id": None,
            "projection_run_id": None,
            "source_asset_kind": "datatable",
            "source_asset_id": uuid.uuid4(),
            "source_materialization_id": None,
            "source_locator": None,
            "output_locator": None,
            "projector_id": "tabular.test",
            "write_scope": "materialization:test",
            "confidence": 1.0,
            "review_status": "accepted",
        }
        for _ in range(2)
    ]

    buffers.persist_relationship_insert_values(
        _Session(dialect_name="postgresql"), relationships=relationships
    )

    assert copied == relationships
    assert len(recorded) == 1
    assert recorded[0]["project_id"] == project_id
    assert recorded[0]["tenant_id"] == tenant_id
    assert [row["resource_id"] for row in recorded[0]["rows"]] == [
        relationship["id"] for relationship in relationships
    ]


def test_relationship_orm_buffer_records_branch_changes_in_one_bulk_call(
    monkeypatch: Any,
) -> None:
    recorded: list[dict[str, Any]] = []

    def fake_record_created_branch_changes(session: Any, **kwargs: Any) -> int:
        recorded.append(kwargs)
        return len(kwargs["rows"])

    monkeypatch.setattr(
        "backend.modules.project_branches.created_changes.record_created_branch_changes",
        fake_record_created_branch_changes,
    )
    monkeypatch.setattr(relationship_writes, "is_main_owned", lambda _row, _session: False)
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    edges = [
        EntityRelationship(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=uuid.uuid4(),
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_type="played_at",
        )
        for _ in range(2)
    ]
    session = _BulkSession()

    relationship_writes.persist_new_tabular_relationships(session, relationships=edges)

    assert session.saved == edges
    assert len(recorded) == 1
    assert [row["resource_id"] for row in recorded[0]["rows"]] == [edge.id for edge in edges]
    # A widen from a later batch must reach the stored row: the edge is no
    # longer transient, so _track_edge_mutation hands it to the session.
    assert all(not sa_inspect(edge).transient for edge in edges)


def test_drained_pending_edge_widens_the_stored_row() -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    from_entity = SimpleNamespace(id=uuid.uuid4(), project_id=project_id, tenant_id=tenant_id)
    to_entity = SimpleNamespace(id=uuid.uuid4(), project_id=project_id, tenant_id=tenant_id)
    envelope = SimpleNamespace(tenant_id=tenant_id, project_id=project_id, project_branch_id=None)
    key = (from_entity.id, to_entity.id, "appeared_in")
    stored = EntityRelationship(
        tenant_id=tenant_id,
        project_id=project_id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="appeared_in",
        properties={},
        valid_from=datetime(2026, 1, 5, tzinfo=UTC),
        valid_to=datetime(2026, 1, 5, tzinfo=UTC),
    )
    drained = buffers.PendingTabularRelationship(
        id=stored.id,
        created_at=stored.created_at,
        updated_at=stored.updated_at,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="appeared_in",
        properties={},
        projection_values={},
        valid_from=stored.valid_from,
        valid_to=stored.valid_to,
        persisted=True,
    )
    # The reloaded row is a persistent ORM object in the real flow.
    make_transient_to_detached(stored)
    session = _LookupSession(stored)
    cache: dict[Any, Any] = {key: drained}

    edge = relationship_writes._upsert_tabular_relationship(
        session,
        project_id=project_id,
        from_entity=from_entity,
        to_entity=to_entity,
        relationship_type="appeared_in",
        properties={},
        projection_envelope=envelope,
        relationship_cache=cache,
        skip_existing_lookup=True,
        pending_new_relationships=[],
        pending_new_relationship_values=[],
        pending_new_relationship_edges=[],
        valid_from=datetime(2026, 2, 1, tzinfo=UTC),
        valid_to=datetime(2026, 2, 1, tzinfo=UTC),
        widen_interval=True,
    )

    assert edge is stored
    assert cache[key] is stored
    assert (stored.valid_from, stored.valid_to) == (
        datetime(2026, 1, 5, tzinfo=UTC),
        datetime(2026, 2, 1, tzinfo=UTC),
    )
    assert session.added == [stored]


class _LookupSession:
    def __init__(self, stored: EntityRelationship) -> None:
        self._stored = stored
        self.added: list[Any] = []

    def scalars(self, stmt: Any) -> Any:
        return SimpleNamespace(first=lambda: self._stored)

    def add(self, obj: Any) -> None:
        self.added.append(obj)


class _Session:
    def __init__(self, *, dialect_name: str) -> None:
        self.info = {}
        self._bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect_name))
        self.executed: list[tuple[Any, dict[str, Any]]] = []

    def get_bind(self) -> Any:
        return self._bind

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self.executed.append((statement, params or {}))
        return SimpleNamespace(mappings=lambda: [])


class _BulkSession:
    def __init__(self) -> None:
        self.saved: list[EntityRelationship] = []
        self.info: dict[str, Any] = {}

    def bulk_save_objects(self, relationships: list[EntityRelationship]) -> None:
        self.saved.extend(relationships)
