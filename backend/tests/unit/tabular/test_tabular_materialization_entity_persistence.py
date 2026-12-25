"""High-cardinality entity persistence must stay bulk and observable."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import object_state
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    entities,
    inserts,
    projection_refresh,
    relationship_buffers,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

pytestmark = pytest.mark.unit


def test_unchanged_entity_refresh_reuses_large_alias_and_property_values() -> None:
    mapping_id = uuid.uuid4()
    properties = {"score": 7, "_tabular": {"row_key": "row-key"}}
    entity = Entity(
        project_id=uuid.uuid4(),
        entity_type="game",
        canonical_name="Game 1",
        aliases=["Game 1"],
        properties=properties,
        context_summary="Materialized from DataTable Games",
        source_mapping_id=mapping_id,
        source_identity_key="row-key",
    )
    original_aliases = entity.aliases
    original_properties = entity.properties

    entities._refresh_tabular_entity(
        entity,
        mapping=SimpleNamespace(id=mapping_id),
        datatable=SimpleNamespace(display_name="Games"),
        validation=SimpleNamespace(entity_type="game"),
        canonical_name="Game 1",
        properties=properties,
        projection_envelope=SimpleNamespace(),
        projection_column_values={},
    )

    assert entity.aliases is original_aliases
    assert entity.properties is original_properties


def test_existing_entity_projection_refresh_is_one_exact_set_update(
    db_session,
    project: Project,
) -> None:
    foreign_project = Project(
        tenant_id=project.tenant_id,
        name="Foreign project",
        owner_id=project.owner_id,
    )
    db_session.add(foreign_project)
    db_session.flush()
    target_entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="game",
            canonical_name=f"Game {index}",
            properties={},
        )
        for index in range(2)
    ]
    untouched = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="game",
        canonical_name="Untouched",
        properties={},
    )
    foreign_entity = Entity(
        tenant_id=foreign_project.tenant_id,
        project_id=foreign_project.id,
        entity_type="game",
        canonical_name="Foreign project game",
        properties={},
    )
    db_session.add_all([*target_entities, untouched, foreign_entity])
    projection_run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        projector_id="tabular:test",
        write_scope="tabular:test",
    )
    db_session.flush()

    entity_update_statements: list[str] = []
    bind = db_session.get_bind()

    def record_statement(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().startswith("UPDATE entities SET"):
            entity_update_statements.append(statement)

    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        entities.bulk_update_tabular_entity_projection_columns(
            db_session,
            entity_ids={entity.id for entity in target_entities} | {foreign_entity.id},
            projection_envelope=envelope,
        )
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)

    db_session.expire_all()
    assert len(entity_update_statements) == 1
    assert {db_session.get(Entity, entity.id).projection_run_id for entity in target_entities} == {
        projection_run.id
    }
    assert db_session.get(Entity, untouched.id).projection_run_id is None
    assert db_session.get(Entity, foreign_entity.id).projection_run_id is None


def test_direct_entity_values_match_model_copy_values(monkeypatch: pytest.MonkeyPatch) -> None:
    project_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    fixed_now = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(entities, "utcnow", lambda: fixed_now)
    mapping = SimpleNamespace(id=mapping_id, project_id=project_id)
    datatable = SimpleNamespace(
        id=datatable_id,
        display_name="Games",
        live_transaction_id=uuid.uuid4(),
    )
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["game_id"],
        name_column="name",
        property_mappings=[{"property": "score", "column": "score"}],
        relationship_mappings=[],
    )
    envelope = SimpleNamespace(tenant_id=uuid.uuid4(), project_branch_id=branch_id)
    projection_values = {
        "projection_run_id": uuid.uuid4(),
        "source_asset_kind": "datatable",
        "source_asset_id": datatable_id,
        "source_materialization_id": uuid.uuid4(),
        "source_locator": {"row": 4},
        "output_locator": {"entity": "game"},
        "projector_id": "tabular:test",
        "write_scope": "tabular:test",
        "confidence": 0.75,
        "review_status": "proposed",
    }
    properties = {"score": 3, "_tabular": {"row_key": "game-4"}}
    model = entities.new_tabular_entity(
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        canonical_name="Game 4",
        properties=properties,
        projection_envelope=envelope,
        projection_column_values=projection_values,
        entity_id=entity_id,
    )
    direct = entities.new_tabular_entity_values(
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        canonical_name="Game 4",
        properties=properties,
        projection_envelope=envelope,
        projection_column_values=projection_values,
        entity_id=entity_id,
    )

    values = entities.tabular_entity_value(model)
    # Set only when an entity is archived or merged, so a new row leaves them out.
    assert values.pop("archived_reason") is None
    assert values.pop("fold_provenance") is None
    assert values == direct


def test_direct_entity_values_are_not_dropped_by_empty_batch_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    direct = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "project_branch_id": None,
        "tenant_id": uuid.uuid4(),
        "canonical_name": "Player",
        "entity_type": "person",
    }
    persisted: list[dict[str, object]] = []
    monkeypatch.setattr(
        inserts,
        "acquire_identifier_claim_scope_locks",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        inserts,
        "persist_new_tabular_entities",
        lambda _session, *, entities, values=None, progress_callback=None: persisted.extend(
            values or []
        ),
    )

    inserts.persist_materialized_row_inserts(
        MagicMock(info={}),
        MaterializedRows(pending_new_entity_values=[direct]),
    )

    assert persisted == [direct]


def test_direct_contribution_values_match_model_copy_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_now = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(relationship_buffers, "utcnow", lambda: fixed_now)
    contribution_id = uuid.uuid4()
    projection_values = {
        "projection_run_id": uuid.uuid4(),
        "source_asset_kind": "datatable",
        "source_asset_id": uuid.uuid4(),
        "source_materialization_id": None,
        "source_locator": {"row": 4},
        "output_locator": {"properties": ["canonical_name"]},
        "projector_id": "tabular:test",
        "write_scope": "tabular:test",
        "confidence": 0.75,
        "review_status": "proposed",
    }
    envelope = SimpleNamespace(project_branch_id=uuid.uuid4())
    inputs = {
        "tenant_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "datatable_id": uuid.uuid4(),
        "mapping_id": uuid.uuid4(),
        "materialization_run_id": uuid.uuid4(),
        "entity_id": uuid.uuid4(),
        "source_transaction_id": uuid.uuid4(),
        "row_key": "game-4",
        "source_columns": {"id": 4},
        "identity_values": {"id": 4},
        "projection_envelope": envelope,
        "output_properties": (),
        "contribution_id": contribution_id,
        "projection_column_values": projection_values,
    }
    direct = relationship_buffers.entity_tabular_entity_contribution_value(**inputs)
    model = EntityTabularContribution.model_construct(**direct)

    assert relationship_buffers.entity_tabular_contribution_value(model) == direct


def test_row_persistence_does_not_probe_entity_types_per_entity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        project_id=uuid.uuid4(),
        entity_type="person",
        canonical_name="Player",
        properties={},
    )
    pending = [entity] * 100_000
    persisted_batches: list[int] = []
    progress: list[tuple[str, int | None, int | None]] = []

    def persist_once(_session, *, entities, progress_callback=None):
        persisted_batches.append(len(entities))
        if progress_callback is not None:
            progress_callback(len(entities), len(entities))
        return len(entities)

    monkeypatch.setattr(inserts, "persist_new_tabular_entities", persist_once)
    monkeypatch.setattr(
        object_state,
        "is_operational_entity_type",
        lambda *_args, **_kwargs: pytest.fail("per-entity type lookup during persistence"),
    )
    monkeypatch.setattr(
        object_state,
        "ensure_object_state",
        lambda *_args, **_kwargs: pytest.fail("per-entity state write during persistence"),
    )

    result = MaterializedRows(pending_new_entities=pending)
    inserts.persist_materialized_row_inserts(
        MagicMock(info={}),
        result,
        progress_callback=lambda stage, done, total: progress.append((stage, done, total)),
    )

    assert persisted_batches == [100_000]
    assert progress == [("persisting_entity_values", 100_000, 100_000)]


def test_drain_partitions_legacy_contributions_in_one_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TrackingContributions(list):
        iterations = 0

        def __iter__(self):
            self.iterations += 1
            return super().__iter__()

    def contribution(*, entity_id, relationship_id):
        return SimpleNamespace(
            entity_id=entity_id,
            relationship_id=relationship_id,
            tenant_id=None,
            project_id=uuid.uuid4(),
            project_branch_id=None,
        )

    both = contribution(entity_id=uuid.uuid4(), relationship_id=uuid.uuid4())
    entity_only = contribution(entity_id=uuid.uuid4(), relationship_id=None)
    relationship_only = contribution(entity_id=None, relationship_id=uuid.uuid4())
    contributions = TrackingContributions([entity_only, relationship_only, both])
    entity_lanes: list[list[object]] = []
    relationship_lanes: list[list[object]] = []

    monkeypatch.setattr(inserts, "acquire_identifier_claim_scope_locks", lambda *_args: None)
    monkeypatch.setattr(inserts, "persist_new_tabular_entities", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(
        inserts, "persist_existing_tabular_entity_updates", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(
        inserts,
        "persist_entity_tabular_contribution_values",
        lambda _session, values: entity_lanes.append(values),
    )
    monkeypatch.setattr(
        inserts,
        "entity_tabular_contribution_value",
        lambda contribution: contribution,
    )
    monkeypatch.setattr(
        inserts,
        "persist_relationship_contribution_inserts",
        lambda _session, values: relationship_lanes.append(values) if values else 0,
    )
    monkeypatch.setattr(inserts, "persist_new_tabular_relationships", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(inserts, "persist_relationship_insert_values", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(
        inserts,
        "persist_relationship_contribution_insert_values",
        lambda *_args, **_kwargs: 0,
    )

    result = MaterializedRows(pending_tabular_contributions=contributions)
    timings = inserts.persist_materialized_row_inserts(MagicMock(info={}), result)

    # One scan builds the scope set and one scan partitions both lanes. The
    # old pair of comprehensions required a third iteration here.
    assert contributions.iterations == 2
    assert entity_lanes == [[entity_only, both]]
    assert relationship_lanes == [[relationship_only, both]]
    assert timings.item_counts["split_tabular_contributions"] == 3


def test_projection_and_index_scopes_exclude_unchanged_prior_entities() -> None:
    unchanged_id = uuid.uuid4()
    changed_id = uuid.uuid4()
    new_id = uuid.uuid4()
    purged_id = uuid.uuid4()

    def row(
        entity_id,
        *,
        is_new=False,
        changed=False,
        property_purged=False,
        compiled_existing=False,
    ):
        return {
            "entity_id": entity_id,
            "is_new": is_new,
            "changed": changed,
            "property_purged": property_purged,
            "compiled_existing": compiled_existing,
        }

    result = MaterializedRows(
        pending_run_entities=[
            row(unchanged_id),
            row(changed_id, changed=True),
            row(new_id, is_new=True),
            row(purged_id, property_purged=True),
        ]
    )

    assert list(result.entity_id_windows(10, "projection_refresh")) == [[changed_id]]
    compiled_id = uuid.uuid4()
    result.pending_run_entities.append(row(compiled_id, changed=True, compiled_existing=True))
    assert list(
        result.entity_id_windows(
            10,
            "projection_refresh",
            include_compiled_existing=False,
        )
    ) == [[changed_id]]
    assert list(result.entity_id_windows(10, "indexable")) == [
        [changed_id, new_id, purged_id, compiled_id]
    ]


def test_legacy_projection_refresh_keeps_current_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    legacy_id = uuid.uuid4()
    envelope = object()
    calls: list[tuple[set[uuid.UUID], object]] = []

    class Rows:
        def entity_id_windows(self, size, scope, *, distinct, include_compiled_existing):
            assert (size, scope, distinct, include_compiled_existing) == (
                5_000,
                "projection_refresh",
                True,
                False,
            )
            return iter([[legacy_id]])

    monkeypatch.setattr(
        projection_refresh,
        "bulk_update_tabular_entity_projection_columns",
        lambda _session, *, entity_ids, projection_envelope: calls.append(
            (entity_ids, projection_envelope)
        ),
    )
    projection_refresh.refresh_changed_entity_projection_columns(
        MagicMock(info={}), row_result=Rows(), projection_envelope=envelope
    )

    assert calls == [({legacy_id}, envelope)]
