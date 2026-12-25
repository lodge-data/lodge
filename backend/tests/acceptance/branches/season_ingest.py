"""Materialization plumbing for the season scenario: sources, mappings, runs."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    input_plan,
    native_store,
    selected_source,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    schedule_property_index_run,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

if TYPE_CHECKING:
    from backend.tests.acceptance.branches.scenario import Scenario


def patch_sources(
    monkeypatch: pytest.MonkeyPatch, rows: dict[uuid.UUID, list[dict[str, Any]]]
) -> None:
    """Serve datatable rows to materialization; storage is not what is under test."""

    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    source = fake_arrow_open_row_stream_by_table(rows)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    # The fixture holds an outer transaction; physical VACUUM cannot truncate
    # its tables until teardown. Resolution and its committed state still run.
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.runs.run_maintenance."
        "maintain_committed_identity_resolution_run_tables",
        lambda _session: None,
    )


def run_materialization(
    session: Session,
    project: Project,
    mapping: TabularOntologyMapping,
    table: DataTable,
    *,
    branch_id: uuid.UUID | None = None,
) -> TabularOntologyMaterializationRun:
    """What the materialization worker does for one queued run."""

    with project_branch_scope(branch_id):
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            schema_fingerprint=mapping.schema_fingerprint,
            source_transaction_id=table.live_transaction_id,
            execution_options={
                "relationship_dependency_fingerprint": relationship_dependency_fingerprint(
                    session, mapping=mapping
                )
            },
            actor_id=project.owner_id,
            status="running",
        )
        session.add(run)
        session.flush()
        result = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=run,
        )
        session.commit()
        session.refresh(result)
        assert result.status == "completed", result.failures
        pending = result.execution_options.get("property_index_work_pending") or {}
        schedule_property_index_run(
            session,
            materialization_run=result,
            rows_total=pending.get("rows_total"),
            scratch_generation=(
                uuid.UUID(pending["generation"]) if pending.get("generation") else None
            ),
        )
        session.commit()
        resolution_id = promote_pending_resolution_run(
            session, project_id=project.id, entity_type_name=mapping.mapping_config["entity_type"]
        )
        if resolution_id is not None:
            execute_queued_resolution_run(session, run_id=resolution_id)
        # Loaded inside the run's scope: a branch run is invisible from Main.
        session.refresh(result)
    return result


def add_mapping(
    session: Session, table: DataTable, config: dict[str, Any], *, branch_id: uuid.UUID | None
) -> TabularOntologyMapping:
    fingerprint = tabular_mapping.schema_fingerprint(table)
    with project_branch_scope(branch_id):
        mapping = TabularOntologyMapping(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            project_branch_id=branch_id,
            datatable_id=table.id,
            version=1,
            status="active",
            name=f"{table.display_name} mapping",
            schema_fingerprint=fingerprint,
            mapping_config={**config, "schema_fingerprint": fingerprint},
        )
        session.add(mapping)
        session.commit()
        session.refresh(mapping)
        return mapping


def players_mapping_config(scenario: Scenario) -> dict[str, Any]:
    return {
        "entity_type": "player",
        "display_name": "Player",
        "identity_columns": ["player_id"],
        "name_column": "player_name",
        "aggregation": "time_series",
        "property_mappings": [{"property": "position", "column": "position", "type": "string"}],
        "time_series_properties": [
            {
                "property": "points",
                "timestamp_column": "game_date",
                "value_column": "points",
                "value_type": "number",
            }
        ],
        "relationship_mappings": [
            {
                "relationship_type": "plays_for",
                "source_columns": ["team_id"],
                "target_mapping_id": str(scenario.teams_mapping.id),
                "target_identity_columns": ["team_id"],
                "target_entity_type": "team",
            }
        ],
        "property_provenance_mode": "row",
    }
