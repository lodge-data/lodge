"""Opt-in queued-worker benchmark for a full-size resolution preflight.
Set ``LODGE_RUN_FULL_RESOLUTION_PREFLIGHT_BENCH=1`` against a disposable
database. Defaults build 450,000 Main entities on a 17-property mapping
plus 460,000 branch entities on a 74-property mapping.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import timedelta
from time import perf_counter

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.tests.integration.modeling.full_preflight_benchmark_support import (
    QueryTelemetry,
    build_full_preflight_report,
    independent_session,
    load_claim_output_summary,
    property_mappings,
    seed_production_branch_ledger,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_FULL_RESOLUTION_PREFLIGHT_BENCH") != "1",
        reason="set LODGE_RUN_FULL_RESOLUTION_PREFLIGHT_BENCH=1",
    ),
]

_MAIN_ROWS = int(os.environ.get("LODGE_FULL_PREFLIGHT_MAIN_ROWS", "450000"))
_BRANCH_ROWS = int(os.environ.get("LODGE_FULL_PREFLIGHT_BRANCH_ROWS", "460000"))
_MAX_SECONDS = float(os.environ.get("LODGE_FULL_PREFLIGHT_MAX_SECONDS", "60"))
_MAX_RSS_MIB = float(os.environ.get("LODGE_FULL_PREFLIGHT_MAX_RSS_MIB", "1024"))
_BRANCH_LEDGER_ROWS = int(os.environ.get("LODGE_FULL_PREFLIGHT_LEDGER_ROWS", "958153"))
_NAMESPACE = "gameid"


def _seed_shape(
    engine: Engine,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, tuple[uuid.UUID, ...]]:
    now = utcnow()
    entity_timestamp = now - timedelta(seconds=1)
    token = uuid.uuid4().hex
    with Session(engine) as session:
        owner = User(
            tenant_id=None,
            email=f"full-preflight-{token}@test.local",
            display_name="Full preflight benchmark",
        )
        session.add(owner)
        session.commit()
        project = Project(
            tenant_id=None,
            name=f"Full preflight {token}",
            owner_id=owner.id,
        )
        session.add(project)
        session.commit()
        active_revision = EntityGraphRevision(
            tenant_id=None,
            project_id=project.id,
            revision_number=1,
            status=GRAPH_REVISION_ACTIVE,
            source_kind="baseline",
            metadata_json={"membership_count": 0},
        )
        session.add(active_revision)
        session.commit()
        project.active_entity_graph_revision_id = active_revision.id
        session.add(project)
        session.commit()
        table = DataTable(
            tenant_id=None,
            project_id=project.id,
            display_name="Games production shape",
            pg_table_name=f"dt_{token}",
            columns=[{"name": "gameid", "type": "TEXT"}],
            storage_format="postgres",
        )
        branch = ProjectBranch(
            tenant_id=None,
            project_id=project.id,
            name=f"games-v13-{token}",
        )
        main_mapping = TabularOntologyMapping(
            tenant_id=None,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="active",
            name="Games Main",
            schema_fingerprint=f"main-{token}",
            mapping_config={
                "entity_type": "game",
                "identity_columns": ["gameid"],
                "property_mappings": [
                    {"property": "source_game_id", "column": "gameid", "type": "string"},
                    *property_mappings("main_property", 16),
                ],
            },
        )
        namespace = IdentityNamespace(
            tenant_id=None,
            name=_NAMESPACE,
            display_name="Game ID",
        )
        session.add_all([table, branch])
        session.commit()
        session.add_all([main_mapping, namespace])
        session.commit()
        main_projection = OntologyProjectionRun(
            tenant_id=None,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            projector_id="tabular_entity_projector",
            write_scope="entity:game",
            status="failed",
            completed_at=now,
            metadata_json={
                "mapping_id": str(main_mapping.id),
                "schema_fingerprint": main_mapping.schema_fingerprint,
            },
        )
        session.add(main_projection)
        session.commit()
        main_projection_id = main_projection.id

        with selected_branch_scope(branch.id):
            branch_mapping = TabularOntologyMapping(
                tenant_id=None,
                project_id=project.id,
                project_branch_id=branch.id,
                datatable_id=table.id,
                version=13,
                status="active",
                name="Games v13",
                schema_fingerprint=f"branch-{token}",
                mapping_config={
                    "entity_type": "game",
                    "identity_columns": ["gameid"],
                    "property_mappings": [
                        {"property": "gameid", "column": "gameid", "type": "string"},
                        {
                            "property": "court_metrics_game_id",
                            "column": "gameid",
                            "type": "string",
                        },
                        *property_mappings("property", 72),
                    ],
                },
            )
            contract = EntityResolutionContract(
                tenant_id=None,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type_name="game",
                version=1,
                enabled=True,
                strategy="deterministic_only",
                hard_identifier_namespaces=[_NAMESPACE],
                weak_identifier_namespaces=[],
                splink_blocking_config={},
                activation_gate_config={
                    "enabled": True,
                    "max_duplicate_block_size": 200,
                    "fail_on_candidate_truncation": True,
                    "max_hard_identifier_conflicts": 0,
                    "max_candidate_pairs_considered": 10_000_000,
                    "max_divergent_composite_key_blocks": 0,
                    "max_divergent_duplicate_block_size": 25,
                },
            )
            session.add_all([branch_mapping, contract])
            session.commit()

            branch_projections = tuple(
                OntologyProjectionRun(
                    tenant_id=None,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    source_asset_kind="datatable",
                    source_asset_id=table.id,
                    projector_id="tabular_entity_projector",
                    write_scope="entity:game",
                    status="failed",
                    completed_at=now,
                    metadata_json={
                        "mapping_id": str(branch_mapping.id),
                        "schema_fingerprint": branch_mapping.schema_fingerprint,
                    },
                )
                for _ in range(4)
            )
            session.add_all(branch_projections)
            session.commit()
            branch_mapping_id = branch_mapping.id
            branch_projection_ids = tuple(run.id for run in branch_projections)
            contract_id = contract.id

        session.execute(
            text(
                """
                WITH main_filler AS (
                  SELECT jsonb_object_agg('main_property_' || n, 'value-' || n) AS payload
                  FROM generate_series(1, 16) n
                ), branch_filler AS (
                  SELECT jsonb_object_agg('property_' || n, 'value-' || n) AS payload
                  FROM generate_series(1, 72) n
                )
                INSERT INTO entities (
                  id, created_at, updated_at, tenant_id, project_id, project_branch_id,
                  entity_type, canonical_name, aliases, properties, mention_count,
                  source_documents, context_summary, review_status, source_asset_kind,
                  source_asset_id, source_locator, source_mapping_id, source_identity_key,
                  projection_run_id
                )
                SELECT
                  gen_random_uuid(), :entity_timestamp, :entity_timestamp, NULL::uuid,
                  :project_id, NULL::uuid, 'game', 'Main game ' || row_number,
                  ARRAY[]::varchar[],
                  jsonb_build_object(
                    'source_game_id', row_number,
                    '_tabular', jsonb_build_object(
                      'mapping_id', CAST(:main_mapping_id AS text),
                      'identity', jsonb_build_object('gameid', row_number),
                      'row_key', 'main-' || row_number
                    )
                  ) || main_filler.payload,
                  1, ARRAY[]::varchar[], '', 'accepted', 'datatable', :table_id,
                  jsonb_build_object('row_key', 'main-' || row_number),
                  :main_mapping_id, 'main-' || row_number, :main_projection_id
                FROM generate_series(1, :main_rows) row_number
                CROSS JOIN main_filler
                UNION ALL
                SELECT
                  gen_random_uuid(), :entity_timestamp, :entity_timestamp, NULL::uuid,
                  :project_id, :branch_id, 'game', 'Branch game ' || row_number,
                  ARRAY[]::varchar[],
                  jsonb_build_object(
                    'gameid', row_number,
                    'court_metrics_game_id', row_number,
                    '_tabular', jsonb_build_object(
                      'mapping_id', CAST(:branch_mapping_id AS text),
                      'identity', jsonb_build_object('gameid', row_number),
                      'row_key', 'branch-' || row_number
                    )
                  ) || branch_filler.payload,
                  1, ARRAY[]::varchar[], '', 'accepted', 'datatable', :table_id,
                  jsonb_build_object('row_key', 'branch-' || row_number),
                  :branch_mapping_id, 'branch-' || row_number,
                  CASE
                    WHEN row_number <= 366000 THEN :branch_projection_1
                    WHEN row_number <= 416000 THEN :branch_projection_2
                    WHEN row_number <= 446000 THEN :branch_projection_3
                    ELSE :branch_projection_4
                  END
                FROM generate_series(1, :branch_rows) row_number
                CROSS JOIN branch_filler
                """
            ),
            {
                "entity_timestamp": entity_timestamp,
                "project_id": project.id,
                "branch_id": branch.id,
                "table_id": table.id,
                "main_mapping_id": main_mapping.id,
                "branch_mapping_id": branch_mapping_id,
                "main_projection_id": main_projection_id,
                "branch_projection_1": branch_projection_ids[0],
                "branch_projection_2": branch_projection_ids[1],
                "branch_projection_3": branch_projection_ids[2],
                "branch_projection_4": branch_projection_ids[3],
                "main_rows": _MAIN_ROWS,
                "branch_rows": _BRANCH_ROWS,
            },
        )
        seed_production_branch_ledger(
            session,
            project_id=project.id,
            branch_id=branch.id,
            ledger_rows=_BRANCH_LEDGER_ROWS,
        )
        session.commit()
        shape = session.execute(
            text(
                """
                SELECT project_branch_id, count(*)::bigint AS rows
                FROM entities
                WHERE project_id = :project_id AND entity_type = 'game'
                GROUP BY project_branch_id
                """
            ),
            {"project_id": project.id},
        ).all()
        by_branch = {row.project_branch_id: int(row.rows) for row in shape}
        assert by_branch == {
            None: _MAIN_ROWS,
            branch.id: _BRANCH_ROWS,
        }
        ledger_count = session.execute(
            text("SELECT count(*) FROM project_branch_changes WHERE branch_id = :branch_id"),
            {"branch_id": branch.id},
        ).scalar_one()
        assert int(ledger_count) == _BRANCH_LEDGER_ROWS
        property_counts = session.execute(
            text(
                """
                SELECT project_branch_id,
                       (SELECT count(*) FROM jsonb_object_keys(entity.properties::jsonb))
                         AS properties
                FROM entities entity
                WHERE project_id = :project_id AND entity_type = 'game'
                  AND project_branch_id IS NOT DISTINCT FROM :project_branch_id
                LIMIT 1
                """
            ),
            {"project_id": project.id, "project_branch_id": None},
        ).one()
        branch_property_counts = session.execute(
            text(
                """
                SELECT project_branch_id,
                       (SELECT count(*) FROM jsonb_object_keys(entity.properties::jsonb))
                         AS properties
                FROM entities entity
                WHERE project_id = :project_id AND entity_type = 'game'
                  AND project_branch_id = :project_branch_id
                LIMIT 1
                """
            ),
            {"project_id": project.id, "project_branch_id": branch.id},
        ).one()
        assert (int(property_counts.properties), int(branch_property_counts.properties)) == (18, 75)
        return project.id, branch.id, contract_id, branch_projection_ids


def test_queued_worker_full_preflight_matches_games_production_shape(engine: Engine) -> None:
    project_id, branch_id, contract_id, branch_projection_ids = _seed_shape(engine)
    telemetry = QueryTelemetry()
    event.listen(engine, "before_cursor_execute", telemetry.before)
    event.listen(engine, "after_cursor_execute", telemetry.after)
    started = perf_counter()
    try:
        with selected_branch_scope(branch_id), Session(engine) as worker_session:
            run = create_queued_resolution_run(
                worker_session,
                tenant_id=None,
                project_id=project_id,
                contract_id=contract_id,
                run_to_convergence=False,
            )
            worker_session.commit()
            result = execute_queued_resolution_run(
                worker_session,
                run_id=run.id,
                progress_session_factory=lambda: independent_session(engine),
            )
    finally:
        elapsed = perf_counter() - started
        event.remove(engine, "before_cursor_execute", telemetry.before)
        event.remove(engine, "after_cursor_execute", telemetry.after)

    with selected_branch_scope(branch_id), Session(engine) as stale_session:
        stale_session.execute(
            text(
                """
                UPDATE ontology_projection_runs
                SET completed_at = completed_at - INTERVAL '1 day'
                WHERE id = ANY(:projection_ids)
                """
            ),
            {"projection_ids": list(branch_projection_ids)},
        )
        stale_projection = stale_session.get(OntologyProjectionRun, branch_projection_ids[-1])
        assert stale_projection is not None
        stale_projection.metadata_json = {
            **stale_projection.metadata_json,
            "mapping_id": str(uuid.uuid4()),
        }
        stale_session.add(stale_projection)
        stale_session.commit()

    warm_telemetry = QueryTelemetry()
    event.listen(engine, "before_cursor_execute", warm_telemetry.before)
    event.listen(engine, "after_cursor_execute", warm_telemetry.after)
    warm_started = perf_counter()
    try:
        with selected_branch_scope(branch_id), Session(engine) as worker_session:
            warm_run = create_queued_resolution_run(
                worker_session,
                tenant_id=None,
                project_id=project_id,
                contract_id=contract_id,
                run_to_convergence=False,
            )
            worker_session.commit()
            warm_result = execute_queued_resolution_run(
                worker_session,
                run_id=warm_run.id,
                progress_session_factory=lambda: independent_session(engine),
            )
    finally:
        warm_elapsed = perf_counter() - warm_started
        event.remove(engine, "before_cursor_execute", warm_telemetry.before)
        event.remove(engine, "after_cursor_execute", warm_telemetry.after)

    assert result is not None
    assert result.run.status == RESOLUTION_RUN_COMPLETED
    assert result.run.counts["entities_scanned"] == _MAIN_ROWS + _BRANCH_ROWS
    assert result.run.counts["identifier_claims_inserted"] == _MAIN_ROWS + _BRANCH_ROWS
    assert result.run.counts["candidates_generated"] == _BRANCH_ROWS
    assert result.run.counts["decisions_written"] == _BRANCH_ROWS
    assert result.run.counts["activation_gate_status"] == "pass"
    assert warm_result is not None
    assert warm_result.run.status == RESOLUTION_RUN_COMPLETED
    assert warm_result.run.counts["identifier_claims_inserted"] == 0
    assert result.graph_revision is not None
    assert result.run.progress["stage"] == "finalize"

    output = load_claim_output_summary(
        engine, project_id=project_id, branch_id=branch_id, namespace=_NAMESPACE
    )
    assert output.counts == (
        _MAIN_ROWS + _BRANCH_ROWS,
        _MAIN_ROWS + _BRANCH_ROWS,
        _MAIN_ROWS + _BRANCH_ROWS,
        _MAIN_ROWS + _BRANCH_ROWS,
        1 + int(_BRANCH_ROWS > 366000) + int(_BRANCH_ROWS > 416000) + int(_BRANCH_ROWS > 446000),
        _MAIN_ROWS,
    )
    assert output.contribution_count == 0
    assert output.event_payloads == (
        {"claims_inserted": _MAIN_ROWS + _BRANCH_ROWS, "claims_revoked": 0},
    )

    stage_timings = result.run.metadata_json["resolution_stage_timings_sec"]
    required_stages = {
        "identity_statistics_refresh",
        "identifier_claim_backfill",
        "entity_embedding_preflight",
        "active_entity_count",
        "activation_preflight_candidates",
        "graph_revision_compile",
    }
    missing_stages = required_stages - stage_timings.keys()
    assert not missing_stages, missing_stages
    report, peak_rss = build_full_preflight_report(
        main_rows=_MAIN_ROWS,
        branch_rows=_BRANCH_ROWS,
        claims_inserted=result.run.counts["identifier_claims_inserted"],
        elapsed=elapsed,
        warm_elapsed=warm_elapsed,
        stage_timings=stage_timings,
        postcommit_maintenance_sec=result.run.metadata_json.get(
            "post_commit_resolution_table_maintenance_sec"
        ),
        telemetry=telemetry,
        warm_telemetry=warm_telemetry,
    )
    if os.environ.get("LODGE_FULL_PREFLIGHT_EXPLAIN") == "1":
        report["warm_claim_insert_plan"] = telemetry.explain_claim_insert(engine)
        report["warm_coverage_plan"] = warm_telemetry.explain_warm_coverage(engine)
    print(json.dumps(report, indent=2, sort_keys=True))
    assert elapsed < _MAX_SECONDS, report
    assert warm_elapsed < _MAX_SECONDS, report
    assert peak_rss < _MAX_RSS_MIB, report
