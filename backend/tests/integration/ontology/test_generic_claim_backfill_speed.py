"""Opt-in production-shape benchmark for generic identifier-claim backfill."""

from __future__ import annotations

import os
import resource
import sys
import uuid
from datetime import datetime, timedelta, timezone
from time import perf_counter
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_GENERIC_CLAIM_SPEED_BENCH") != "1",
        reason="set LODGE_RUN_GENERIC_CLAIM_SPEED_BENCH=1 for the scale benchmark",
    ),
]

_MAIN_ROWS = int(os.environ.get("LODGE_GENERIC_CLAIM_MAIN_ROWS", "450000"))
_BRANCH_ROWS = int(os.environ.get("LODGE_GENERIC_CLAIM_BRANCH_ROWS", "460000"))
_MAX_SECONDS = 39.0


def test_generic_claim_backfill_matches_games_production_shape(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Games production shape",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "gameid", "type": "TEXT"}],
        storage_format="postgres",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"games-{uuid.uuid4()}",
    )
    main_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Games v1",
        schema_fingerprint="main-games",
        mapping_config={
            "entity_type": "game",
            "identity_columns": ["gameid"],
            "property_mappings": [
                {"property": "source_game_id", "column": "gameid"},
                *[
                    {"property": f"property_{number}", "column": f"column_{number}"}
                    for number in range(1, 17)
                ],
            ],
        },
    )
    db_session.add_all([table, branch, main_mapping])
    db_session.commit()
    main_mapping_id = main_mapping.id
    with selected_branch_scope(branch.id):
        branch_mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            version=13,
            status="active",
            name="Games v13",
            schema_fingerprint="branch-games",
            mapping_config={
                "entity_type": "game",
                "identity_columns": ["gameid"],
                "property_mappings": [
                    {"property": "gameid", "column": "gameid"},
                    {"property": "court_metrics_game_id", "column": "gameid"},
                    *[
                        {"property": f"property_{number}", "column": f"column_{number}"}
                        for number in range(1, 73)
                    ],
                ],
            },
        )
        db_session.add(branch_mapping)
        db_session.commit()
        branch_mapping_id = branch_mapping.id

    db_session.add(
        IdentityNamespace(
            tenant_id=project.tenant_id,
            name="court_metrics_game_id",
            display_name="Court Metrics Game ID",
        )
    )
    db_session.commit()
    completion_time = datetime.now(timezone.utc) + timedelta(hours=1)
    main_projection_ids: list[uuid.UUID] = []
    for number in range(15):
        projection = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            projector_id=f"bench-main-{number}",
            write_scope=f"bench-main-{number}",
            status="failed" if number == 0 else "blocked",
            completed_at=completion_time,
            metadata_json={
                "mapping_id": str(main_mapping_id),
                "schema_fingerprint": "main-games",
            },
        )
        db_session.add(projection)
        main_projection_ids.append(projection.id)
    with selected_branch_scope(branch.id):
        branch_projection_ids: list[uuid.UUID] = []
        for number in range(15):
            projection = OntologyProjectionRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                source_asset_kind="datatable",
                source_asset_id=table.id,
                projector_id=f"bench-branch-{number}",
                write_scope=f"bench-branch-{number}",
                status="failed",
                completed_at=completion_time,
                metadata_json={
                    "mapping_id": str(branch_mapping_id),
                    "schema_fingerprint": "branch-games",
                },
            )
            db_session.add(projection)
            branch_projection_ids.append(projection.id)
        db_session.commit()
    db_session.execute(
        text(
            """
            WITH main_filler AS (
              SELECT jsonb_object_agg('property_' || n, 'value-' || n) AS payload
              FROM generate_series(1, 16) n
            ), branch_filler AS (
              SELECT jsonb_object_agg('property_' || n, 'value-' || n) AS payload
              FROM generate_series(1, 72) n
            )
            INSERT INTO entities (
              id, created_at, updated_at, tenant_id, project_id, project_branch_id,
              entity_type, canonical_name, aliases, properties, mention_count,
              source_documents, context_summary, review_status, source_mapping_id,
              source_identity_key, projection_run_id
            )
            SELECT
              gen_random_uuid(), statement_timestamp(), statement_timestamp(),
              :tenant_id, :project_id, NULL, 'game', 'Main game ' || row_number,
              ARRAY[]::varchar[],
              jsonb_build_object(
                'source_game_id', 'MAIN-' || row_number,
                '_tabular', jsonb_build_object(
                  'mapping_id', CAST(:main_mapping_id AS text),
                  'identity', jsonb_build_object('gameid', 'MAIN-' || row_number),
                  'row_key', 'main-' || row_number
                )
              ) || main_filler.payload,
              1, ARRAY[]::varchar[], '', 'accepted', :main_mapping_id,
              'main-' || row_number,
              (CAST(:main_projection_ids AS uuid[]))[
                1 + ((row_number - 1) % cardinality(CAST(:main_projection_ids AS uuid[])))
              ]
            FROM generate_series(1, :main_rows) row_number
            CROSS JOIN main_filler
            UNION ALL
            SELECT
              gen_random_uuid(), statement_timestamp(), statement_timestamp(),
              :tenant_id, :project_id, :branch_id, 'game', 'Branch game ' || row_number,
              ARRAY[]::varchar[],
              jsonb_build_object(
                'gameid', 'CM-' || row_number,
                'court_metrics_game_id', 'CM-' || row_number,
                '_tabular', jsonb_build_object(
                  'mapping_id', CAST(:branch_mapping_id AS text),
                  'identity', jsonb_build_object('gameid', 'CM-' || row_number),
                  'row_key', 'branch-' || row_number
                )
              ) || branch_filler.payload,
              1, ARRAY[]::varchar[], '', 'accepted', :branch_mapping_id,
              'branch-' || row_number,
              (CAST(:branch_projection_ids AS uuid[]))[
                1 + ((row_number - 1) % cardinality(CAST(:branch_projection_ids AS uuid[])))
              ]
            FROM generate_series(1, :branch_rows) row_number
            CROSS JOIN branch_filler
            """
        ),
        {
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "branch_id": branch.id,
            "main_mapping_id": main_mapping_id,
            "branch_mapping_id": branch_mapping_id,
            "main_projection_ids": main_projection_ids,
            "branch_projection_ids": branch_projection_ids,
            "main_rows": _MAIN_ROWS,
            "branch_rows": _BRANCH_ROWS,
        },
    )
    db_session.commit()

    with selected_branch_scope(branch.id):
        rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        cold_started = perf_counter()
        with patch(
            "backend.modules.ontology.identity_resolution.claims.claims.iter_entity_claim_sources",
            side_effect=AssertionError("production shape must use the set-based path"),
        ):
            cold_inserted = backfill_identifier_claims_for_project(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="game",
                configured_namespaces=("court_metrics_game_id",),
            )
        db_session.commit()
        cold_elapsed = perf_counter() - cold_started
        warm_started = perf_counter()
        warm_inserted = backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            configured_namespaces=("court_metrics_game_id",),
        )
        db_session.commit()
        warm_elapsed = perf_counter() - warm_started
        rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    assert cold_inserted == _BRANCH_ROWS
    assert warm_inserted == 0
    assert cold_elapsed < _MAX_SECONDS
    assert warm_elapsed < _MAX_SECONDS
    rss_scale = 1024 * 1024 if sys.platform == "darwin" else 1024
    print(
        {
            "scanned": _MAIN_ROWS + _BRANCH_ROWS,
            "inserted": cold_inserted,
            "cold_elapsed_sec": round(cold_elapsed, 3),
            "warm_elapsed_sec": round(warm_elapsed, 3),
            "python_peak_rss_mib": round(rss_after / rss_scale, 1),
            "python_peak_rss_delta_mib": round(max(0, rss_after - rss_before) / rss_scale, 1),
            "budget_sec": _MAX_SECONDS,
        }
    )
