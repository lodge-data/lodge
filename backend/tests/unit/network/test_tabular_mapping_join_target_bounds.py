"""Old-vs-new equivalence for join-table relationship target resolution.

``join_target_reference.reference_join_targets`` is the Python resolver the
DuckDB store replaced; every fixture below runs through both and the per-row
identities (values AND order), the per-match valid windows, and the distinct
target row keys must agree exactly.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.dialects import postgresql
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _json_hash,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    input_plan,
    join_target_loader,
    join_targets,
    relationship_target_preload,
    target_cursor,
    target_scratch,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
    JoinTargetStore,
    close_relationship_target_resolvers,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    resolved_join_interval,
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _prepare_relationship_target_resolvers,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping
from backend.tests.unit.misc.join_target_reference import random_fixture, reference_join_targets
from backend.tests.unit.network.test_tabular_mapping_join_targets import (
    _assert_cursor_matches_reference,
    _store_for,
)


def test_direct_target_preload_scopes_keys_to_the_requested_mapping() -> None:
    """The bounded probe must not scan sibling mappings on one data table."""

    statements = []

    class Result:
        def __iter__(self):
            return iter(["target-row"])

        def close(self) -> None:
            return None

    class SessionStub:
        def scalars(self, statement):
            statements.append(statement)
            return Result()

    target_mapping = SimpleNamespace(
        id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        datatable_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        project_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
    )

    assert relationship_target_preload.bounded_relationship_target_row_keys(
        SessionStub(),
        target_mapping=target_mapping,
        target_mapping_ids=[target_mapping.id],
        target_entity_type="venue",
        tenant_id=None,
    ) == {"target-row"}

    assert len(statements) == 1
    sql = str(statements[0].compile(dialect=postgresql.dialect())).lower()
    assert "entity_tabular_contributions.mapping_id = any" in sql
    assert "entity_tabular_contributions.relationship_id is null" in sql


def test_store_close_removes_scratch_database() -> None:
    store = JoinTargetStore({0: random_fixture(7, key_width=1, with_interval=False)["rel"]})
    scratch = Path(store._scratch.name)
    assert scratch.exists()
    store.build()
    store.close()
    assert not scratch.exists()
    with pytest.raises(RuntimeError):
        store.connection  # noqa: B018


def test_join_store_refuses_an_unsupported_memory_cap_before_creating_scratch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    created: list[Path] = []

    class TrackingTemporaryDirectory:
        def __init__(self, **_kwargs):
            created.append(tmp_path)

    monkeypatch.setattr(join_targets, "_DUCKDB_MEMORY_LIMIT", "32MB")
    monkeypatch.setattr(target_scratch.tempfile, "TemporaryDirectory", TrackingTemporaryDirectory)
    with pytest.raises(MappingValidationError, match="at least 64MB"):
        JoinTargetStore({0: random_fixture(7, key_width=1, with_interval=False)["rel"]})
    assert created == []


@pytest.mark.parametrize("memory_limit", ["64MB", "128MB"])
def test_join_store_supported_memory_caps_preserve_results(
    memory_limit: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(join_targets, "_DUCKDB_MEMORY_LIMIT", memory_limit)
    fixture = random_fixture(811, key_width=2, with_interval=False)
    reference = reference_join_targets(fixture["rel"], fixture["join_rows"], fixture["rows"])
    store = _store_for([fixture])
    try:
        _assert_cursor_matches_reference(
            store.cursor(0), reference, access_order=list(range(len(fixture["rows"])))
        )
    finally:
        store.close()


def test_cursor_identity_and_row_state_stay_page_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(join_targets, "SOURCE_ROWS_PER_PAGE", 37)
    rel = {
        "relationship_type": "bounded_target",
        "source_columns": ["source_id"],
        "target_identity_columns": ["id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }
    store = JoinTargetStore({0: rel})
    for row_index in range(10_000):
        store.add_join_rows(
            [0],
            [{"source_id": row_index, "target_id": row_index}],
        )
        store.add_source_key([0], row_index, [row_index])
    store.build()
    try:
        cursor = store.cursor(0)
        batch_sizes = [len(batch) for batch in cursor.identity_batches(batch_size=113)]
        assert sum(batch_sizes) == 10_000
        assert max(batch_sizes) <= 113
        assert not hasattr(cursor, "_identities")
        assert [identity for identity, _target, _interval in cursor.records(5_000)] == [
            {"id": 5_000}
        ]
    finally:
        store.close()


def test_one_source_row_with_extreme_fanout_stays_match_batch_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target_cursor, "MATCH_ROWS_PER_FETCH", 31)
    rel = {
        "relationship_type": "extreme_fanout",
        "source_columns": ["source_id"],
        "target_identity_columns": ["id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }
    store = JoinTargetStore({0: rel})
    store.add_join_rows(
        [0],
        [{"source_id": "one", "target_id": index} for index in range(10_000)],
    )
    store.add_source_key([0], 0, ["one"])
    store.build()
    try:
        cursor = store.cursor(0)
        seen = 0
        peak_buffered = 0
        for _identity, _target, _interval in cursor.records(0):
            seen += 1
            peak_buffered = max(peak_buffered, len(cursor._buffer))
        assert seen == 10_000
        assert peak_buffered <= 30
    finally:
        store.close()


def test_prepare_resolvers_join_form_pages_targets_from_duckdb(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue_table, venue_mapping = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    venue_table.columns = [{"name": "id", "type": "BIGINT"}]
    db_session.add(venue_table)
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=venue_table.id,
        mapping_id=venue_mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    venues: dict[int, uuid.UUID] = {}
    for venue_id in (347, 512):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="venue",
            canonical_name=f"Venue {venue_id}",
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=venue_table.id,
                mapping_id=venue_mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=_row_key(venue_table.id, {"id": venue_id}),
                identity_values={"id": venue_id},
            )
        )
        venues[venue_id] = entity.id
    join_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Team Venue Links",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "team_id", "type": "TEXT"}, {"name": "venue_id", "type": "BIGINT"}],
        row_count=4,
        source_filename="links.csv",
    )
    db_session.add(join_table)
    db_session.commit()
    join_rows = [
        {"team_id": "275", "venue_id": 347.0, "season": "2021"},
        {"team_id": 275, "venue_id": 512, "season": "2022"},
        {"team_id": "275", "venue_id": 347, "season": "2023"},
        {"team_id": "2294", "venue_id": 999, "season": "2020"},
    ]
    monkeypatch.setattr(
        input_plan,
        "open_row_stream",
        fake_open_row_stream_by_table({join_table.id: join_rows}),
    )
    rel = {
        "relationship_type": "home_venue_for_team",
        "source_columns": ["id"],
        "target_identity_columns": ["id"],
        "target_mapping_id": str(venue_mapping.id),
        "join_table_id": str(join_table.id),
        "join_source_columns": ["team_id"],
        "join_target_columns": ["venue_id"],
        "valid_from_column": "season",
        "valid_to_column": "season",
    }
    rows = [{"id": 2294.0}, {"id": "275"}, {"id": None}, {"id": "1"}]
    statements: list[str] = []
    progress: list[tuple[str, int | None, int | None]] = []
    stage_timings: dict[str, float] = {}

    def capture_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_statement)
    resolved = []
    scratch: Path | None = None
    try:
        resolved = _prepare_relationship_target_resolvers(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validation=MappingValidation(
                entity_type="team",
                identity_columns=["id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[rel],
            ),
            rows=RowSource.from_list(rows),
            progress_callback=lambda stage, completed, total: progress.append(
                (stage, completed, total)
            ),
            stage_timings_sec=stage_timings,
        )
        # Target identities are resolved in bounded batches. A run-sized
        # PostgreSQL staging table would retain every join identity until the
        # final lookup and is intentionally absent.
        assert not any("tmp_tabular_target_identities_" in statement for statement in statements)
        if db_session.get_bind().dialect.name == "postgresql":
            assert any(
                "contribution.mapping_id =" in statement
                and "contribution.row_key = requested.row_key" in statement
                and "join lateral" in statement.lower()
                for statement in statements
            )
            assert not any("distinct on" in statement.lower() for statement in statements)
        assert len(resolved) == 1
        resolver = resolved[0]
        assert resolver.join_targets is not None
        scratch = Path(resolver.join_targets.store._scratch.name)
        reference_identities, reference_intervals = reference_join_targets(rel, join_rows, rows)
        assert reference_identities
        statements.clear()
        for row_index, row in enumerate(rows):
            identities = []
            for identity, target in row_relationship_targets(
                resolver, row=row, row_index=row_index
            ):
                identities.append(identity)
                expected_entity_id = venues.get(identity["id"])
                assert (target.id if target is not None else None) == expected_entity_id
                assert (
                    resolved_join_interval(resolver, row_index=row_index, target_identity=identity)
                    == reference_intervals[(row_index, _json_hash(identity))]
                )
            assert identities == reference_identities.get(row_index, [])
        # Row resolution itself is DuckDB-only: never a PostgreSQL query per edge.
        assert statements == []
        # Endpoint state stays in the spill store; no run-wide Python target map.
        assert resolver.target_entities_by_row_key == {}
        assert resolver.join_targets.store.connection.execute(
            "SELECT count(*) FROM target_entities"
        ).fetchone() == (2,)
        assert {
            "loading_relationship_join_rows",
            "loading_relationship_source_keys",
            "building_relationship_join_targets",
            "staging_relationship_target_identities",
            "resolving_relationship_target_entities",
        } <= {stage for stage, _completed, _total in progress}
        assert {
            "relationship_join_table_scan",
            "relationship_source_key_scan",
            "relationship_join_build",
            "relationship_target_identity_stage",
            "relationship_target_entity_lookup",
        } <= stage_timings.keys()
    finally:
        event.remove(bind, "before_cursor_execute", capture_statement)
        close_relationship_target_resolvers(resolved)
    assert scratch is not None and not scratch.exists()


def test_prepare_resolvers_closes_store_when_join_table_is_missing(
    db_session: Session,
    project: Project,
) -> None:
    _, venue_mapping = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    created: list[JoinTargetStore] = []
    original = join_target_loader.JoinTargetStore

    class _Tracking(original):  # type: ignore[misc,valid-type]
        def __init__(self, relationships):
            super().__init__(relationships)
            created.append(self)

    join_target_loader.JoinTargetStore = _Tracking  # type: ignore[misc]
    try:
        with pytest.raises(MappingValidationError, match="was not found"):
            _prepare_relationship_target_resolvers(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                validation=MappingValidation(
                    entity_type="team",
                    identity_columns=["id"],
                    name_column=None,
                    property_mappings=[],
                    relationship_mappings=[
                        {
                            "relationship_type": "home_venue_for_team",
                            "source_columns": ["id"],
                            "target_identity_columns": ["id"],
                            "target_mapping_id": str(venue_mapping.id),
                            "join_table_id": str(uuid.uuid4()),
                            "join_source_columns": ["team_id"],
                            "join_target_columns": ["venue_id"],
                        }
                    ],
                ),
                rows=RowSource.from_list([{"id": "1"}]),
            )
    finally:
        join_target_loader.JoinTargetStore = original  # type: ignore[misc]
    assert len(created) == 1
    assert not Path(created[0]._scratch.name).exists()


def test_direct_target_preload_is_bounded_by_byte_budget(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    row_keys = set()
    for index in range(5):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="venue",
            canonical_name=f"Venue {index}",
        )
        db_session.add(entity)
        db_session.flush()
        row_key = _row_key(table.id, {"id": index})
        row_keys.add(row_key)
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=row_key,
                identity_values={"id": index},
            )
        )
    db_session.flush()
    per_key = relationship_target_preload.ESTIMATED_RETAINED_BYTES_PER_KEY + 200
    preload = relationship_target_preload.bounded_relationship_target_row_keys

    monkeypatch.setattr(
        relationship_target_preload, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", per_key * 5
    )
    assert (
        preload(
            db_session,
            target_mapping=mapping,
            target_mapping_ids=[mapping.id],
            target_entity_type="venue",
            tenant_id=project.tenant_id,
        )
        == row_keys
    )
    monkeypatch.setattr(
        relationship_target_preload, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", per_key * 4
    )
    assert (
        preload(
            db_session,
            target_mapping=mapping,
            target_mapping_ids=[mapping.id],
            target_entity_type="venue",
            tenant_id=project.tenant_id,
        )
        is None
    )
