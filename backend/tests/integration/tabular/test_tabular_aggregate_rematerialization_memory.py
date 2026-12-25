"""Aggregate-per-identity materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.existing_state as existing_state
import backend.modules.ontology.tabular_mapping.materialization.native_store as native_store
from backend.core.tables.storage import archive_stream
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    stale_output_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
    RelationshipKey,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


def test_aggregate_per_identity_rerun_bounds_memory_and_preserves_relationships(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated roster rows remain one player with complete team history."""

    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person", "basketball_team"],
        relationship_types=[("person_associated_with_team", "person", "basketball_team")],
    )
    team_table = _datatable(
        db_session,
        project,
        name="Teams",
        columns=_columns("teamid", "team_name"),
        pk_columns=["teamid"],
        row_count=2,
    )
    player_table = _datatable(
        db_session,
        project,
        name="Players",
        columns=_columns("playerid", "full_name", "teamid", "gender", "class_year"),
        pk_columns=["playerid"],
        row_count=3,
    )
    team_mapping = _mapping(
        db_session,
        team_table,
        entity_type="basketball_team",
        identity_columns=["teamid"],
        name_column="team_name",
    )
    player_mapping = _mapping(
        db_session,
        player_table,
        entity_type="person",
        identity_columns=["playerid"],
        name_column="full_name",
        property_mappings=[
            {"property": "gender", "column": "gender", "type": "string"},
            {"property": "class_year", "column": "class_year", "type": "string"},
        ],
        relationship_mappings=[
            {
                "relationship_type": "person_associated_with_team",
                "source_columns": ["teamid"],
                "target_mapping_id": str(team_mapping.id),
                "target_identity_columns": ["teamid"],
                "target_entity_type": "basketball_team",
            }
        ],
    )
    player_mapping.mapping_config = {
        **player_mapping.mapping_config,
        "aggregation": "aggregate_per_identity",
    }
    db_session.add(player_mapping)
    # A person keeps every team their rows name, so both edges stay live. The type is
    # single-valued by default, which keeps only the latest row's team.
    relationship_type = db_session.scalars(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == project.id,
            RelationshipTypeDefinition.name == "person_associated_with_team",
        )
    ).one()
    relationship_type.cardinality = CARDINALITY_MANY_TO_MANY
    db_session.add(relationship_type)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table(
            {
                team_table.id: [
                    {"teamid": "A", "team_name": "Alpha"},
                    {"teamid": "B", "team_name": "Beta"},
                ],
                player_table.id: [
                    {
                        "playerid": "P1",
                        "full_name": "Ada Player",
                        "teamid": "A",
                        "gender": "F",
                        "class_year": "Freshman",
                    },
                    {
                        "playerid": "P1",
                        "full_name": "Ada Player",
                        "teamid": "B",
                        "gender": "F",
                        "class_year": "Sophomore",
                    },
                    {
                        "playerid": "P1",
                        "full_name": "Ada Player",
                        "teamid": "B",
                        "gender": "F",
                        "class_year": "Sophomore",
                    },
                ],
            }
        ),
    )
    created_scratch: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def tracked_temporary_directory(*args: object, **kwargs: object):
        scratch = real_temporary_directory(*args, **kwargs)
        created_scratch.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", tracked_temporary_directory)
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)
    monkeypatch.setattr(existing_state, "LARGE_MATERIALIZATION_ROWS", 1)
    monkeypatch.setattr(stale_output_rows, "STALE_RELATIONSHIP_SCAN_BATCH_SIZE", 1)
    cached_relationship_counts: list[int] = []
    released_relationship_counts: list[int] = []
    stale_cleanup_batch_sizes: list[int] = []
    original_prefetch = ExistingRelationshipCache.prefetch
    original_release = ExistingRelationshipCache.release_window
    original_cleanup_batches = stale_output_rows._relationship_contribution_batches

    def tracked_prefetch(
        self: ExistingRelationshipCache,
        keys: Iterable[RelationshipKey],
    ) -> None:
        original_prefetch(self, keys)
        cached_relationship_counts.append(len(self))

    def tracked_release(self: ExistingRelationshipCache) -> None:
        original_release(self)
        released_relationship_counts.append(len(self))

    monkeypatch.setattr(ExistingRelationshipCache, "prefetch", tracked_prefetch)
    monkeypatch.setattr(ExistingRelationshipCache, "release_window", tracked_release)

    def tracked_cleanup_batches(*args: object, **kwargs: object):
        for batch in original_cleanup_batches(*args, **kwargs):
            stale_cleanup_batch_sizes.append(len(batch))
            yield batch

    monkeypatch.setattr(
        stale_output_rows,
        "_relationship_contribution_batches",
        tracked_cleanup_batches,
    )

    team_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=team_mapping,
        datatable=team_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    player_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=player_mapping,
        datatable=player_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=player_mapping,
        datatable=player_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert team_run.status == "completed"
    assert player_run.status == "completed", player_run.failures
    assert player_run.row_count == 3
    assert player_run.entity_count == 1
    assert player_run.relationship_count == 2
    assert rerun.status == "completed", rerun.failures
    assert rerun.entity_count == 1
    assert rerun.relationship_count == 2
    assert max(cached_relationship_counts) <= 1
    assert released_relationship_counts and set(released_relationship_counts) == {0}
    assert len(stale_cleanup_batch_sizes) >= 2
    assert max(stale_cleanup_batch_sizes) == 1
    player = next(
        entity for entity in _entities(db_session, project) if entity.entity_type == "person"
    )
    assert player.canonical_name == "Ada Player"
    assert player.properties["gender"] == "F"
    # A conflicting value is stored as an explicit null, so an older one is cleared.
    assert player.properties["class_year"] is None
    assert player.properties["_tabular"]["aggregate_conflict_columns"] == [
        "class_year",
        "teamid",
    ]
    assert player.properties["_tabular"]["aggregate_observed_values"] == {
        "class_year": ["Freshman", "Sophomore"],
        "teamid": ["A", "B"],
    }
    relationships = list(
        db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.from_entity_id) == player.id,
                EntityRelationship.relationship_type == "person_associated_with_team",
            )
        ).all()
    )
    assert len(relationships) == 2
    assert created_scratch and all(not path.exists() for path in created_scratch)


@pytest.mark.parametrize("failure_mode", ["return", "raise"])
def test_native_aggregate_scratch_closes_on_core_early_exit(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    failure_mode: str,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person"],
    )
    table = _datatable(
        db_session,
        project,
        name="People",
        columns=_columns("person_id", "name"),
        pk_columns=["person_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["person_id"],
        name_column="name",
    )
    mapping.mapping_config = {**mapping.mapping_config, "aggregation": "aggregate_per_identity"}
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table(
            {table.id: [{"person_id": "p1", "name": "A"}, {"person_id": "p1", "name": "B"}]}
        ),
    )
    created_scratch: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def tracked_temporary_directory(*args: object, **kwargs: object):
        scratch = real_temporary_directory(*args, **kwargs)
        created_scratch.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", tracked_temporary_directory)

    def stop_after_prepare(_session: object, **kwargs: object):
        if failure_mode == "raise":
            raise RuntimeError("forced post-prepare failure")
        return kwargs["run"]

    monkeypatch.setattr(
        materialization_core.relationship_preflight,
        "relationship_preflight_failure",
        stop_after_prepare,
    )

    if failure_mode == "raise":
        with pytest.raises(RuntimeError, match="forced post-prepare failure"):
            materialize_tabular_ontology_mapping(
                db_session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
            )
    else:
        returned = materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        assert returned.id is not None
    assert created_scratch and all(not path.exists() for path in created_scratch)


def _archive_materialization_fixture(
    session: Session,
    project: Project,
    tmp_path: Path,
    rows: list[dict[str, str]],
) -> tuple[DataTable, TabularOntologyMapping, Path]:
    _seed_ontology(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person"],
    )
    source = tmp_path / "people.parquet"
    pq.write_table(
        pa.table(
            {
                "person_id": [row["person_id"] for row in rows],
                "name": [row["name"] for row in rows],
            }
        ),
        source,
    )
    table = _datatable(
        session,
        project,
        name="Archived people",
        columns=_columns("person_id", "name"),
        pk_columns=["person_id"],
        row_count=len(rows),
    )
    table.archived_parquet_key = "people.parquet"
    session.add(table)
    session.commit()
    mapping = _mapping(
        session,
        table,
        entity_type="person",
        identity_columns=["person_id"],
        name_column="name",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "aggregate_per_identity",
    }
    session.add(mapping)
    session.commit()
    return table, mapping, source


def _track_materialization_scratch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Path]:
    created: list[Path] = []
    real_temporary_directory = tempfile.TemporaryDirectory

    def tracked_temporary_directory(*args: object, **kwargs: object):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(tempfile, "TemporaryDirectory", tracked_temporary_directory)
    return created


def test_full_chain_archive_materialization_is_replayable_and_bounded(
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping, source = _archive_materialization_fixture(
        db_session,
        project,
        tmp_path,
        [
            {"person_id": "p1", "name": "Ada"},
            {"person_id": "p1", "name": "Ada"},
            {"person_id": "p2", "name": "Grace"},
        ],
    )
    fetched: list[str] = []

    def fetch(key: str, destination: Path) -> int:
        fetched.append(key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", fetch)
    created = _track_materialization_scratch(monkeypatch, tmp_path)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed", run.failures
    assert run.row_count == 3
    assert run.entity_count == 2
    assert fetched == ["people.parquet"]
    assert [
        (entity.canonical_name, entity.entity_type) for entity in _entities(db_session, project)
    ] == [
        ("Ada", "person"),
        ("Grace", "person"),
    ]
    assert created and all(not path.exists() for path in created)


def test_full_chain_archive_materialization_cancellation_releases_scratch(
    db_session: Session,
    project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [{"person_id": f"p{index % 200}", "name": f"Person {index}"} for index in range(30_000)]
    table, mapping, source = _archive_materialization_fixture(db_session, project, tmp_path, rows)
    fetched: list[str] = []

    def fetch(key: str, destination: Path) -> int:
        fetched.append(key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", fetch)
    created = _track_materialization_scratch(monkeypatch, tmp_path)

    class Cancelled(RuntimeError):
        pass

    progress_events: list[tuple[str, int | None]] = []

    def cancel_after_first_native_batch(
        stage: str, current: int | None, _total: int | None
    ) -> None:
        progress_events.append((stage, current))
        if stage == "preparing_rows" and current is not None and current > 0:
            raise Cancelled("archive materialization cancelled")

    with pytest.raises(Cancelled, match="archive materialization cancelled"):
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            progress_callback=cancel_after_first_native_batch,
        )

    assert fetched == ["people.parquet"]
    assert any(
        stage == "preparing_rows" and current is not None and current > 0
        for stage, current in progress_events
    )
    assert created and all(not path.exists() for path in created)
