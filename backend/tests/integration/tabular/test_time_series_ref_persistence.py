from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    finalize_time_series_property_ref_stage,
    prepare_time_series_property_ref_stage,
    write_time_series_property_refs_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_sql import (
    time_series_source_ref_coverage_statement,
)
from backend.modules.ontology.timeseries.source_refs import (
    datatable_backed_entity_ids,
    list_entity_timeseries_refs,
)

pytestmark = pytest.mark.integration


class _Scratch:
    def __init__(self) -> None:
        self.generation = uuid.uuid4()
        self.seen: set[str] = set()

    def write_keys(self, _kind: str, entries: dict[str, bool]) -> set[str]:
        new_keys = set(entries).difference(self.seen)
        self.seen.update(entries)
        return new_keys


def _seed_run_entities(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    entities: list[tuple[uuid.UUID, dict[str, str]]],
) -> None:
    session.execute(
        text(
            "INSERT INTO tabular_materialization_run_entities ("
            "run_id, generation, ordinal, row_key, entity_id, contribution_id, "
            "identity_filter_key, identity_filter) VALUES ("
            ":run_id, :generation, :ordinal, :row_key, :entity_id, :contribution_id, "
            ":identity_filter_key, CAST(:identity_filter AS jsonb))"
        ),
        [
            {
                "run_id": run_id,
                "generation": generation,
                "ordinal": ordinal,
                "row_key": str(entity_id),
                "entity_id": entity_id,
                "contribution_id": uuid.uuid4(),
                "identity_filter_key": _identity_filter_key(identities),
                "identity_filter": json.dumps(identities),
            }
            for ordinal, (entity_id, identities) in enumerate(entities)
        ],
    )


def _validation(value_suffix: str = "") -> MappingValidation:
    return MappingValidation(
        entity_type="team",
        identity_columns=["team_id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="time_series",
        time_series_properties=[
            {
                "property": f"stat_{index}",
                "timestamp_column": "game_date",
                "value_column": f"value_{index}{value_suffix}",
                "value_type": "number",
            }
            for index in range(65)
        ],
    )


def _create_temp_tables(session: Session) -> None:
    _create_ref_target_temp_table(session)
    _create_source_target_temp_tables(session)
    session.execute(
        text(
            "CREATE TEMP TABLE tabular_materialization_run_entities ("
            "run_id uuid NOT NULL, generation uuid NOT NULL, ordinal bigint NOT NULL, "
            "row_key text NOT NULL, entity_id uuid NOT NULL, contribution_id uuid NOT NULL, "
            "identity_filter_key text, identity_filter jsonb) ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(
        text(
            "CREATE TEMP TABLE tabular_materialization_run_keys ("
            "run_id uuid NOT NULL, generation uuid NOT NULL, kind text NOT NULL, key text NOT NULL)"
            " ON COMMIT PRESERVE ROWS"
        )
    )
    session.commit()


def _active_mapping_scope(session: Session, mapping_ids: list[uuid.UUID]) -> None:
    session.execute(
        text(
            "CREATE TEMP TABLE tabular_ontology_mappings ("
            "id uuid PRIMARY KEY, status text NOT NULL) ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(
        text("INSERT INTO tabular_ontology_mappings (id, status) VALUES (:id, 'active')"),
        [{"id": mapping_id} for mapping_id in mapping_ids],
    )


def _create_ref_target_temp_table(session: Session) -> None:
    session.execute(
        text(
            "CREATE TEMP TABLE entity_timeseries_property_refs ("
            "id uuid PRIMARY KEY, created_at timestamptz NOT NULL, "
            "updated_at timestamptz NOT NULL, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid, entity_id uuid NOT NULL, mapping_id uuid NOT NULL, "
            "materialization_run_id uuid NOT NULL, datatable_id uuid NOT NULL, "
            "property_name text NOT NULL, timestamp_column text NOT NULL, "
            "value_column text NOT NULL, value_type text NOT NULL, "
            "identity_filter_key text NOT NULL, identity_filter jsonb NOT NULL)"
            " ON COMMIT PRESERVE ROWS"
        )
    )


def _create_source_target_temp_tables(session: Session) -> None:
    session.execute(
        text(
            "CREATE TEMP TABLE entity_timeseries_property_definitions ("
            "id uuid PRIMARY KEY, created_at timestamptz NOT NULL, "
            "updated_at timestamptz NOT NULL, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid, mapping_id uuid NOT NULL, "
            "definition_fingerprint text NOT NULL, property_name text NOT NULL, "
            "timestamp_column text NOT NULL, value_column text NOT NULL, value_type text NOT NULL, "
            "shadow text NOT NULL) ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(
        text(
            "CREATE UNIQUE INDEX entity_ts_property_definition_key ON "
            "entity_timeseries_property_definitions "
            "(mapping_id, project_branch_id, definition_fingerprint, "
            "property_name) NULLS NOT DISTINCT"
        )
    )
    session.execute(
        text(
            "CREATE TEMP TABLE entity_timeseries_source_refs ("
            "id uuid PRIMARY KEY, created_at timestamptz NOT NULL, "
            "updated_at timestamptz NOT NULL, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid, entity_id uuid NOT NULL, mapping_id uuid NOT NULL, "
            "datatable_id uuid NOT NULL, definition_fingerprint text NOT NULL, "
            "identity_filter_key text NOT NULL, identity_filter jsonb NOT NULL) "
            "ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(
        text(
            "CREATE UNIQUE INDEX entity_ts_source_ref_key ON entity_timeseries_source_refs "
            "(entity_id, mapping_id, project_branch_id, identity_filter_key) NULLS NOT DISTINCT"
        )
    )
    session.execute(
        text(
            "CREATE TEMP TABLE entity_timeseries_source_ref_coverage ("
            "id uuid PRIMARY KEY, created_at timestamptz NOT NULL, "
            "updated_at timestamptz NOT NULL, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid, mapping_id uuid NOT NULL, materialization_run_id uuid, "
            "definition_fingerprint text NOT NULL, source_count bigint NOT NULL, "
            "definition_count bigint NOT NULL) "
            "ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(
        text(
            "CREATE UNIQUE INDEX entity_ts_source_coverage_key "
            "ON entity_timeseries_source_ref_coverage "
            "(mapping_id, project_branch_id) NULLS NOT DISTINCT"
        )
    )
    session.execute(
        text(
            "CREATE UNIQUE INDEX entity_timeseries_property_refs_source_key "
            "ON entity_timeseries_property_refs "
            "(entity_id, property_name, mapping_id, project_branch_id, identity_filter_key) "
            "NULLS NOT DISTINCT"
        )
    )


def test_postgres_ref_upsert_is_bounded_idempotent_and_stale_safe(db_session: Session) -> None:
    """Execute the production write shape, including a fenced-session commit."""

    _create_temp_tables(db_session)
    tenant_id = uuid.uuid4()
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    scratch = _Scratch()
    stage = prepare_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        tenant_id=tenant_id,
        scratch=scratch,  # type: ignore[arg-type]
        validation=_validation(),
    )
    assert stage is not None
    db_session.commit()
    entity_one, entity_two = uuid.uuid4(), uuid.uuid4()
    entities = [(entity_one, {"team_id": "T1"}), (entity_two, {"team_id": "T2"})]
    stage_timings = StageTimings()

    # The row ledger is populated by the production batch drain. Ref merging
    # is intentionally deferred until finalization so all entities fan out once.
    _seed_run_entities(
        db_session,
        run_id=run.id,
        generation=scratch.generation,
        entities=entities,
    )
    write_time_series_property_refs_batch(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=_validation(),
        tenant_id=tenant_id,
        materialized_entities=entities,
        stage=stage,
        stage_timings_sec=stage_timings,
    )
    db_session.commit()
    assert db_session.scalar(text("SELECT count(*) FROM entity_timeseries_property_refs")) == 0
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_keys (run_id, generation, kind, key) "
            "VALUES (:run_id, :generation, 'time_series_ref', :key)"
        ),
        [
            {
                "run_id": run.id,
                "generation": scratch.generation,
                "key": f"{entity_id}\x1f{_identity_filter_key(identities)}",
            }
            for entity_id, identities in entities
        ],
    )
    finalize_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=_validation(),
        tenant_id=tenant_id,
        stage=stage,
        stage_timings_sec=stage_timings,
    )
    db_session.commit()
    assert db_session.scalar(text("SELECT count(*) FROM entity_timeseries_property_refs")) == 0
    assert db_session.scalar(text("SELECT count(*) FROM entity_timeseries_source_refs")) == 2
    assert (
        db_session.scalar(text("SELECT count(*) FROM entity_timeseries_property_definitions")) == 65
    )
    assert stage_timings.item_counts["time_series_source_refs.sql_merge_sources"] == 2


def test_postgres_ref_upsert_refreshes_changed_pointer_without_duplicate(
    db_session: Session,
) -> None:
    """Changed source metadata updates the indexed pointer in place."""

    _create_temp_tables(db_session)
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    tenant_id = uuid.uuid4()
    first_run = SimpleNamespace(id=uuid.uuid4())
    second_run = SimpleNamespace(id=uuid.uuid4())
    scratch = _Scratch()
    first_validation = _validation()
    stage = prepare_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        tenant_id=tenant_id,
        scratch=scratch,  # type: ignore[arg-type]
        validation=first_validation,
    )
    assert stage is not None
    entity_id = uuid.uuid4()
    write_time_series_property_refs_batch(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=first_run,
        validation=first_validation,
        tenant_id=tenant_id,
        materialized_entities=[(entity_id, {"team_id": "T1"})],
        stage=stage,
    )
    _seed_run_entities(
        db_session,
        run_id=first_run.id,
        generation=scratch.generation,
        entities=[(entity_id, {"team_id": "T1"})],
    )
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_keys (run_id, generation, kind, key) "
            "VALUES (:run_id, :generation, 'time_series_ref', :key)"
        ),
        {
            "run_id": first_run.id,
            "generation": scratch.generation,
            "key": f"{entity_id}\x1f{_identity_filter_key({'team_id': 'T1'})}",
        },
    )
    finalize_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=first_run,
        validation=first_validation,
        tenant_id=tenant_id,
        stage=stage,
    )
    db_session.commit()
    original = db_session.execute(
        text(
            "SELECT id, created_at, definition_fingerprint FROM entity_timeseries_source_refs "
            "WHERE entity_id = :entity_id"
        ),
        {"entity_id": entity_id},
    ).one()

    second_stage = prepare_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        tenant_id=tenant_id,
        scratch=scratch,  # type: ignore[arg-type]
        validation=_validation("_changed"),
    )
    assert second_stage is not None
    write_time_series_property_refs_batch(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=second_run,
        validation=_validation("_changed"),
        tenant_id=tenant_id,
        materialized_entities=[(entity_id, {"team_id": "T1"})],
        stage=second_stage,
    )
    _seed_run_entities(
        db_session,
        run_id=second_run.id,
        generation=scratch.generation,
        entities=[(entity_id, {"team_id": "T1"})],
    )
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_keys (run_id, generation, kind, key) "
            "VALUES (:run_id, :generation, 'time_series_ref', :key)"
        ),
        {
            "run_id": second_run.id,
            "generation": scratch.generation,
            "key": f"{entity_id}\x1f{_identity_filter_key({'team_id': 'T1'})}",
        },
    )
    finalize_time_series_property_ref_stage(
        db_session,
        mapping=mapping,
        datatable=datatable,
        run=second_run,
        validation=_validation("_changed"),
        tenant_id=tenant_id,
        stage=second_stage,
    )
    db_session.commit()
    refreshed = db_session.execute(
        text(
            "SELECT id, created_at, definition_fingerprint "
            "FROM entity_timeseries_source_refs "
            "WHERE entity_id = :entity_id"
        ),
        {"entity_id": entity_id},
    ).one()
    assert refreshed.id == original.id
    assert refreshed.created_at == original.created_at
    assert refreshed.definition_fingerprint != original.definition_fingerprint
    assert db_session.scalar(text("SELECT count(*) FROM entity_timeseries_source_refs")) == 1
    assert (
        db_session.scalar(text("SELECT count(*) FROM entity_timeseries_property_definitions"))
        == 130
    )


def test_stage_reloads_all_temp_tables_after_pooled_connection_swap(engine) -> None:
    """A committed phase may resume on another physical pooled connection."""

    swap_engine = create_engine(
        engine.url,
        pool_size=2,
        max_overflow=0,
        connect_args={"options": "-c timezone=UTC"},
    )
    session = Session(bind=swap_engine)
    blocker = Session(bind=swap_engine)
    try:
        mapping_a = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
        mapping_b = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
        tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
        stage = prepare_time_series_property_ref_stage(
            session,
            mapping=mapping_a,
            tenant_id=tenant_a,
            scratch=_Scratch(),
            validation=_validation("_a"),
        )
        assert stage is not None
        first_pid = session.scalar(text("SELECT pg_backend_pid()"))
        session.commit()

        blocker_pid = blocker.scalar(text("SELECT pg_backend_pid()"))
        second_pid = session.scalar(text("SELECT pg_backend_pid()"))
        assert blocker_pid == first_pid
        assert second_pid != first_pid

        # The target is also connection-local here so the test proves the
        # stage reload happens before the first statement on the new backend.
        _create_ref_target_temp_table(session)
        _create_source_target_temp_tables(session)
        session.execute(
            text(
                "CREATE TEMP TABLE tabular_materialization_run_entities ("
                "run_id uuid NOT NULL, generation uuid NOT NULL, ordinal bigint NOT NULL, "
                "row_key text NOT NULL, entity_id uuid NOT NULL, contribution_id uuid NOT NULL, "
                "identity_filter_key text, identity_filter jsonb) ON COMMIT PRESERVE ROWS"
            )
        )
        session.execute(
            text(
                "CREATE TEMP TABLE tabular_materialization_run_keys ("
                "run_id uuid NOT NULL, generation uuid NOT NULL, kind text NOT NULL, "
                "key text NOT NULL)"
                " ON COMMIT PRESERVE ROWS"
            )
        )
        entity_id = uuid.uuid4()
        run = SimpleNamespace(id=uuid.uuid4())
        scratch = stage.scratch
        datatable_b = SimpleNamespace(id=uuid.uuid4())
        write_time_series_property_refs_batch(
            session,
            mapping=mapping_b,
            datatable=datatable_b,
            run=run,
            validation=_validation("_b"),
            tenant_id=tenant_b,
            materialized_entities=[(entity_id, {"team_id": "B"})],
            stage=stage,
        )
        _seed_run_entities(
            session,
            run_id=run.id,
            generation=scratch.generation,
            entities=[(entity_id, {"team_id": "B"})],
        )
        session.execute(
            text(
                "INSERT INTO tabular_materialization_run_keys "
                "(run_id, generation, kind, key) VALUES "
                "(:run_id, :generation, 'time_series_ref', :key)"
            ),
            {
                "run_id": run.id,
                "generation": scratch.generation,
                "key": f"{entity_id}\x1f{_identity_filter_key({'team_id': 'B'})}",
            },
        )
        finalize_time_series_property_ref_stage(
            session,
            mapping=mapping_b,
            datatable=datatable_b,
            run=run,
            validation=_validation("_b"),
            tenant_id=tenant_b,
            stage=stage,
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM entity_timeseries_source_refs "
                    "WHERE tenant_id = :tenant_id AND mapping_id = :mapping_id"
                ),
                {"tenant_id": tenant_b, "mapping_id": mapping_b.id},
            )
            == 1
        )
        assert (
            session.scalar(
                text(
                    "SELECT value_column FROM entity_timeseries_property_definitions "
                    "WHERE tenant_id = :tenant_id AND mapping_id = :mapping_id "
                    "AND property_name = 'stat_0'"
                ),
                {"tenant_id": tenant_b, "mapping_id": mapping_b.id},
            )
            == "value_0_b"
        )
    finally:
        blocker.rollback()
        blocker.close()
        session.rollback()
        session.close()
        swap_engine.dispose()


def test_normalized_source_read_expands_pinned_definitions_and_rejects_mixed_coverage(
    db_session: Session,
) -> None:
    """Readers use the published definition set, never a live mapping config."""

    _create_temp_tables(db_session)
    tenant_id, project_id, mapping_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _active_mapping_scope(db_session, [mapping_id])
    entity_id, run_id = uuid.uuid4(), uuid.uuid4()
    fingerprint = "a" * 64
    identity_key = _identity_filter_key({"team_id": "T1"})
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_property_definitions ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "definition_fingerprint, property_name, timestamp_column, value_column, "
            "value_type, shadow) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :mapping_id, :fingerprint, "
            "'series', 'game_date', 'points', 'number', 'latest')"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "mapping_id": mapping_id,
            "fingerprint": fingerprint,
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, datatable_id, definition_fingerprint, identity_filter_key, "
            "identity_filter) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :entity_id, :mapping_id, "
            ":datatable_id, :fingerprint, :identity_key, CAST(:identity_filter AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "mapping_id": mapping_id,
            "datatable_id": uuid.uuid4(),
            "fingerprint": fingerprint,
            "identity_key": identity_key,
            "identity_filter": '{"team_id":"T1"}',
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_ref_coverage ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "materialization_run_id, definition_fingerprint, source_count, definition_count) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :mapping_id, "
            ":run_id, :fingerprint, 1, 1)"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "mapping_id": mapping_id,
            "run_id": run_id,
            "fingerprint": fingerprint,
        },
    )
    db_session.commit()
    refs = list_entity_timeseries_refs(
        db_session,
        entity_ids=[entity_id],
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=["series"],
    )[entity_id]
    assert [(ref.property_name, ref.value_column, ref.materialization_run_id) for ref in refs] == [
        ("series", "points", run_id)
    ]


def test_empty_branch_snapshot_shadows_main_normalized_refs(
    db_session: Session,
) -> None:
    """A published zero-row branch snapshot is an intentional empty overlay."""

    _create_temp_tables(db_session)
    tenant_id, project_id, mapping_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    branch_id, entity_id = uuid.uuid4(), uuid.uuid4()
    fingerprint = "a" * 64
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_property_definitions ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "definition_fingerprint, property_name, timestamp_column, value_column, "
            "value_type, shadow) VALUES (:id, now(), now(), :tenant_id, :project_id, "
            ":project_branch_id, "
            ":mapping_id, :fingerprint, 'series', 'game_date', 'points', 'number', 'latest')"
        ),
        [
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "project_branch_id": None,
                "mapping_id": mapping_id,
                "fingerprint": fingerprint,
            },
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "project_branch_id": branch_id,
                "mapping_id": mapping_id,
                "fingerprint": fingerprint,
            },
        ],
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, datatable_id, definition_fingerprint, identity_filter_key, "
            "identity_filter) VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, "
            ":entity_id, :mapping_id, :datatable_id, :fingerprint, 'T1', "
            'CAST(\'{"team_id":"T1"}\' AS jsonb))'
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "mapping_id": mapping_id,
            "datatable_id": uuid.uuid4(),
            "fingerprint": fingerprint,
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_ref_coverage ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "materialization_run_id, definition_fingerprint, source_count, definition_count) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, :project_branch_id, "
            ":mapping_id, :run_id, :fingerprint, :source_count, 1)"
        ),
        [
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "project_branch_id": None,
                "mapping_id": mapping_id,
                "run_id": uuid.uuid4(),
                "fingerprint": fingerprint,
                "source_count": 1,
            },
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "project_branch_id": branch_id,
                "mapping_id": mapping_id,
                "run_id": uuid.uuid4(),
                "fingerprint": fingerprint,
                "source_count": 0,
            },
        ],
    )
    db_session.commit()

    with project_branch_scope(branch_id):
        refs = list_entity_timeseries_refs(
            db_session,
            entity_ids=[entity_id],
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=["series"],
        ).get(entity_id, [])

    assert refs == []
    with project_branch_scope(branch_id):
        assert (
            datatable_backed_entity_ids(
                db_session,
                entity_ids=[entity_id],
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=["series"],
            )
            == set()
        )


def test_empty_branch_snapshot_shadows_main_legacy_membership(
    db_session: Session,
) -> None:
    """A zero-row normalized branch publication also shadows legacy Main refs."""

    _create_temp_tables(db_session)
    tenant_id, project_id, mapping_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    branch_id, entity_id = uuid.uuid4(), uuid.uuid4()
    fingerprint = "e" * 64
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_property_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, materialization_run_id, datatable_id, property_name, timestamp_column, "
            "value_column, value_type, identity_filter_key, identity_filter) VALUES ("
            ":id, now(), now(), :tenant_id, :project_id, NULL, :entity_id, :mapping_id, "
            ":run_id, :datatable_id, 'series', 'recorded_at', 'points', 'number', 'T1', "
            "CAST(:identity_filter AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "mapping_id": mapping_id,
            "run_id": uuid.uuid4(),
            "datatable_id": uuid.uuid4(),
            "identity_filter": '{"team_id":"T1"}',
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_property_definitions ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "definition_fingerprint, property_name, timestamp_column, value_column, value_type, "
            "shadow) VALUES (:id, now(), now(), :tenant_id, :project_id, :branch_id, "
            ":mapping_id, :fingerprint, 'series', 'recorded_at', 'points', 'number', 'latest')"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "branch_id": branch_id,
            "mapping_id": mapping_id,
            "fingerprint": fingerprint,
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_ref_coverage ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "materialization_run_id, definition_fingerprint, source_count, definition_count) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, :branch_id, :mapping_id, "
            ":run_id, :fingerprint, 0, 1)"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "branch_id": branch_id,
            "mapping_id": mapping_id,
            "run_id": uuid.uuid4(),
            "fingerprint": fingerprint,
        },
    )
    db_session.commit()

    with project_branch_scope(branch_id):
        backed_ids = datatable_backed_entity_ids(
            db_session,
            entity_ids=[entity_id],
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=["series"],
        )

    assert backed_ids == set()


def test_normalized_source_read_is_project_scoped(
    db_session: Session,
) -> None:
    """A same-entity ID in another project cannot leak into the scalar read."""

    _create_temp_tables(db_session)
    tenant_id, entity_id = uuid.uuid4(), uuid.uuid4()
    projects = [(uuid.uuid4(), "project_a"), (uuid.uuid4(), "project_b")]
    fingerprint = "b" * 64
    mapping_ids = []
    for project_id, value_column in projects:
        mapping_id = uuid.uuid4()
        mapping_ids.append(mapping_id)
        db_session.execute(
            text(
                "INSERT INTO entity_timeseries_property_definitions ("
                "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
                "definition_fingerprint, property_name, timestamp_column, value_column, "
                "value_type, shadow) VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, "
                ":mapping_id, :fingerprint, 'series', 'game_date', :value_column, 'number', "
                "'latest')"
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "mapping_id": mapping_id,
                "fingerprint": fingerprint,
                "value_column": value_column,
            },
        )
        db_session.execute(
            text(
                "INSERT INTO entity_timeseries_source_refs ("
                "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
                "mapping_id, datatable_id, definition_fingerprint, identity_filter_key, "
                "identity_filter) VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, "
                ":entity_id, :mapping_id, :datatable_id, :fingerprint, 'T1', "
                'CAST(\'{"team_id":"T1"}\' AS jsonb))'
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "entity_id": entity_id,
                "mapping_id": mapping_id,
                "datatable_id": uuid.uuid4(),
                "fingerprint": fingerprint,
            },
        )
        db_session.execute(
            text(
                "INSERT INTO entity_timeseries_source_ref_coverage ("
                "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
                "materialization_run_id, definition_fingerprint, source_count, definition_count) "
                "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :mapping_id, "
                ":run_id, :fingerprint, 1, 1)"
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "mapping_id": mapping_id,
                "run_id": uuid.uuid4(),
                "fingerprint": fingerprint,
            },
        )
    _active_mapping_scope(db_session, mapping_ids)
    db_session.commit()

    refs = list_entity_timeseries_refs(
        db_session,
        entity_ids=[entity_id],
        project_id=projects[0][0],
        tenant_id=tenant_id,
        property_names=["series"],
    )[entity_id]

    assert [(ref.project_id, ref.value_column) for ref in refs] == [projects[0]]


def test_mismatched_normalized_scope_falls_back_to_legacy_publication(
    db_session: Session,
) -> None:
    """A partial/new fingerprint can never be mixed with the old output."""

    _create_temp_tables(db_session)
    tenant_id, project_id, mapping_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _active_mapping_scope(db_session, [mapping_id])
    entity_id, old_run_id = uuid.uuid4(), uuid.uuid4()
    old_fingerprint, new_fingerprint = "a" * 64, "b" * 64
    identity_key = _identity_filter_key({"team_id": "T1"})
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_property_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, materialization_run_id, datatable_id, property_name, timestamp_column, "
            "value_column, value_type, identity_filter_key, identity_filter) VALUES ("
            ":id, now(), now(), :tenant_id, :project_id, NULL, :entity_id, :mapping_id, :run_id, "
            ":datatable_id, 'series', 'game_date', 'old_points', 'number', :identity_key, "
            "CAST(:identity_filter AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "mapping_id": mapping_id,
            "run_id": old_run_id,
            "datatable_id": uuid.uuid4(),
            "identity_key": identity_key,
            "identity_filter": '{"team_id":"T1"}',
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, datatable_id, definition_fingerprint, identity_filter_key, "
            "identity_filter) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :entity_id, :mapping_id, "
            ":datatable_id, :fingerprint, :identity_key, CAST(:identity_filter AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "mapping_id": mapping_id,
            "datatable_id": uuid.uuid4(),
            "fingerprint": new_fingerprint,
            "identity_key": identity_key,
            "identity_filter": '{"team_id":"T1"}',
        },
    )
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_ref_coverage ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
            "materialization_run_id, definition_fingerprint, source_count, definition_count) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :mapping_id, "
            ":run_id, :fingerprint, 1, 1)"
        ),
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "mapping_id": mapping_id,
            "run_id": uuid.uuid4(),
            "fingerprint": old_fingerprint,
        },
    )
    db_session.commit()

    refs = list_entity_timeseries_refs(
        db_session,
        entity_ids=[entity_id],
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=["series"],
    )[entity_id]
    assert [(ref.value_column, ref.materialization_run_id) for ref in refs] == [
        ("old_points", old_run_id)
    ]


def test_unchanged_publication_advances_coverage_without_source_write(
    db_session: Session,
) -> None:
    """Run B owns provenance while immutable source content is reused."""

    _create_temp_tables(db_session)
    tenant_id, project_id, mapping_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    source_id, run_a, run_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fingerprint = "a" * 64
    db_session.execute(
        text(
            "INSERT INTO entity_timeseries_source_refs ("
            "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
            "mapping_id, datatable_id, definition_fingerprint, identity_filter_key, "
            "identity_filter) "
            "VALUES (:id, now(), now(), :tenant_id, :project_id, NULL, :entity_id, :mapping_id, "
            ":datatable_id, :fingerprint, 'T1', CAST('{\"team_id\":\"T1\"}' AS jsonb))"
        ),
        {
            "id": source_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_id": uuid.uuid4(),
            "mapping_id": mapping_id,
            "datatable_id": uuid.uuid4(),
            "fingerprint": fingerprint,
        },
    )
    params = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": None,
        "mapping_id": mapping_id,
        "run_id": run_a,
        "definition_fingerprint": fingerprint,
        "source_count": 1,
        "definition_count": 1,
    }
    assert db_session.execute(time_series_source_ref_coverage_statement(), params).rowcount == 1
    db_session.commit()
    params["run_id"] = run_b
    assert db_session.execute(time_series_source_ref_coverage_statement(), params).rowcount == 1
    db_session.commit()
    assert (
        db_session.scalar(
            text(
                "SELECT materialization_run_id FROM entity_timeseries_source_ref_coverage "
                "WHERE mapping_id = :mapping_id"
            ),
            {"mapping_id": mapping_id},
        )
        == run_b
    )
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entity_timeseries_source_refs WHERE id = :source_id"),
            {"source_id": source_id},
        )
        == 1
    )
