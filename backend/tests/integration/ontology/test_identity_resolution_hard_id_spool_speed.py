"""Opt-in production-shape benchmark for external hard-ID candidate storage."""

from __future__ import annotations

import json
import os
from time import perf_counter

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import RESOLUTION_RUN_COMPLETED
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.tests.integration.modeling.full_preflight_benchmark_support import (
    independent_session,
    peak_rss_mib,
)
from backend.tests.integration.ontology.test_identity_resolution_full_preflight_speed import (
    _BRANCH_ROWS as _SEEDED_BRANCH_ROWS,
)
from backend.tests.integration.ontology.test_identity_resolution_full_preflight_speed import (
    _MAIN_ROWS as _SEEDED_MAIN_ROWS,
)
from backend.tests.integration.ontology.test_identity_resolution_full_preflight_speed import (
    _seed_shape,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_HARD_ID_SPOOL_BENCH") != "1",
        reason="set LODGE_RUN_HARD_ID_SPOOL_BENCH=1",
    ),
]

_EXPECTED_PAIRS = min(
    int(os.environ.get("LODGE_FULL_PREFLIGHT_MAIN_ROWS", "100000")),
    int(os.environ.get("LODGE_FULL_PREFLIGHT_BRANCH_ROWS", "100000")),
)
_EXPECTED_CLAIMS = int(os.environ.get("LODGE_FULL_PREFLIGHT_MAIN_ROWS", "100000")) + int(
    os.environ.get("LODGE_FULL_PREFLIGHT_BRANCH_ROWS", "100000")
)
_DIRECT_RELATIONSHIPS = min(10, _EXPECTED_PAIRS)
_MAX_PREFLIGHT_SECONDS = float(os.environ.get("LODGE_HARD_ID_SPOOL_MAX_PREFLIGHT_SECONDS", "60"))
_MAX_TOTAL_SECONDS = float(os.environ.get("LODGE_HARD_ID_SPOOL_MAX_TOTAL_SECONDS", "600"))
_MAX_RSS_MIB = float(os.environ.get("LODGE_HARD_ID_SPOOL_MAX_RSS_MIB", "1024"))
_REAL_WARM_CLAIMS = os.environ.get("LODGE_HARD_ID_SPOOL_REAL_WARM") == "1"


def _assert_explicit_shape_configuration() -> None:
    requested_main = os.environ.get("LODGE_FULL_PREFLIGHT_MAIN_ROWS")
    requested_branch = os.environ.get("LODGE_FULL_PREFLIGHT_BRANCH_ROWS")
    assert requested_main is not None and requested_branch is not None, (
        "set LODGE_FULL_PREFLIGHT_MAIN_ROWS and "
        "LODGE_FULL_PREFLIGHT_BRANCH_ROWS explicitly before this benchmark"
    )
    assert (int(requested_main), int(requested_branch)) == (
        _SEEDED_MAIN_ROWS,
        _SEEDED_BRANCH_ROWS,
    )
    print(
        json.dumps(
            {
                "benchmark_shape": {
                    "main_rows": _SEEDED_MAIN_ROWS,
                    "branch_rows": _SEEDED_BRANCH_ROWS,
                }
            },
            sort_keys=True,
        )
    )


def _seed_overlapping_claims_and_relationships(
    engine: Engine,
    *,
    project_id,
    branch_id,
    seed_claims: bool,
) -> tuple[int, int]:
    with selected_branch_scope(branch_id), Session(engine) as session:
        namespace_id = session.execute(
            text(
                """
                SELECT id
                FROM identity_namespaces
                WHERE tenant_id IS NULL AND name = 'gameid'
                """
            )
        ).scalar_one()
        inserted_claims = 0
        if seed_claims:
            inserted_claims = int(
                session.execute(
                    text(
                        """
                INSERT INTO entity_identifier_claims (
                    id, created_at, updated_at, tenant_id, project_id,
                    project_branch_id, entity_id, entity_type_name, namespace_id,
                    namespace_name, raw_value, normalized_value, source_asset_kind,
                    source_asset_id, source_locator, confidence, validation_status,
                    metadata_json
                )
                SELECT
                    gen_random_uuid(), now(), now(), NULL::uuid, entity.project_id,
                    entity.project_branch_id, entity.id, entity.entity_type,
                    :namespace_id, 'gameid',
                    regexp_replace(entity.source_locator->>'row_key', '^(main|branch)-', ''),
                    regexp_replace(entity.source_locator->>'row_key', '^(main|branch)-', ''),
                    entity.source_asset_kind, entity.source_asset_id, entity.source_locator,
                    1.0, 'valid',
                    jsonb_build_object('source', 'hard_id_spool_benchmark')
                FROM entities entity
                WHERE entity.project_id = :project_id
                  AND entity.entity_type = 'game'
                    """
                    ),
                    {"namespace_id": namespace_id, "project_id": project_id},
                ).rowcount
                or 0
            )
        inserted_relationships = session.execute(
            text(
                """
                WITH relationship_numbers AS MATERIALIZED (
                    SELECT value::text AS value
                    FROM generate_series(1, :relationship_count) value
                ), main_entities AS MATERIALIZED (
                    SELECT entity.id, entity.source_locator->>'row_key' AS row_key
                    FROM entities entity
                    JOIN relationship_numbers number
                      ON entity.source_locator->>'row_key' = 'main-' || number.value
                    WHERE entity.project_id = :project_id
                      AND entity.project_branch_id IS NULL
                ), branch_entities AS MATERIALIZED (
                    SELECT entity.id, entity.source_locator->>'row_key' AS row_key
                    FROM entities entity
                    JOIN relationship_numbers number
                      ON entity.source_locator->>'row_key' = 'branch-' || number.value
                    WHERE entity.project_id = :project_id
                      AND entity.project_branch_id = :branch_id
                )
                INSERT INTO entity_relationships (
                    id, created_at, updated_at, tenant_id, project_id,
                    project_branch_id, from_entity_id, to_entity_id,
                    relationship_type, properties, confidence, review_status
                )
                SELECT
                    gen_random_uuid(), now(), now(), NULL::uuid, :project_id,
                    NULL::uuid, main.id, branch.id, 'benchmark_related',
                    '{}'::jsonb, 1.0, 'accepted'
                FROM main_entities main
                JOIN branch_entities branch
                  ON substr(branch.row_key, 8) = substr(main.row_key, 6)
                """
            ),
            {
                "project_id": project_id,
                "branch_id": branch_id,
                "relationship_count": _DIRECT_RELATIONSHIPS,
            },
        ).rowcount
        session.commit()
        return inserted_claims, int(inserted_relationships or 0)


def _seed_exact_claims_and_prove_warm(
    engine: Engine,
    *,
    project_id,
    branch_id,
) -> int:
    with selected_branch_scope(branch_id), Session(engine) as session:
        inserted = backfill_identifier_claims_for_project(
            session,
            tenant_id=None,
            project_id=project_id,
            entity_type_name="game",
            configured_namespaces={"gameid"},
        )
        session.commit()
        assert inserted == _EXPECTED_CLAIMS
        for table in (
            "entities",
            "entity_identifier_claims",
            "project_branch_changes",
            "ontology_projection_runs",
            "tabular_ontology_mappings",
        ):
            analyze_table(session, table)
        warm_inserted = backfill_identifier_claims_for_project(
            session,
            tenant_id=None,
            project_id=project_id,
            entity_type_name="game",
            configured_namespaces={"gameid"},
        )
        assert warm_inserted == 0
        session.commit()
        return inserted


def test_queued_worker_external_hard_id_spool_stays_bounded(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_explicit_shape_configuration()
    import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs

    project_id, branch_id, contract_id, _projection_ids = _seed_shape(engine)
    claims_seeded, relationships_seeded = _seed_overlapping_claims_and_relationships(
        engine,
        project_id=project_id,
        branch_id=branch_id,
        seed_claims=not _REAL_WARM_CLAIMS,
    )
    if _REAL_WARM_CLAIMS:
        claims_seeded = _seed_exact_claims_and_prove_warm(
            engine,
            project_id=project_id,
            branch_id=branch_id,
        )
    else:
        monkeypatch.setattr(
            resolution_runs,
            "backfill_identifier_claims_for_project",
            lambda *_args, **_kwargs: 0,
        )
    with Session(engine) as session:
        database_bytes_before = int(
            session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        )
        duplicate_groups_before = int(
            session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM (
                        SELECT normalized_value
                        FROM entity_identifier_claims
                        WHERE project_id = :project_id
                          AND namespace_name = 'gameid'
                          AND revoked_at IS NULL
                          AND (project_branch_id IS NULL OR project_branch_id = :branch_id)
                        GROUP BY normalized_value
                        HAVING count(DISTINCT entity_id) > 1
                    ) duplicate_groups
                    """
                ),
                {"project_id": project_id, "branch_id": branch_id},
            ).scalar_one()
        )
        assert duplicate_groups_before == _EXPECTED_PAIRS
    started = perf_counter()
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
        graph_revision_metadata = (
            dict(result.graph_revision.metadata_json)
            if result is not None and result.graph_revision is not None
            else None
        )
    elapsed = perf_counter() - started
    with Session(engine) as session:
        database_bytes_after = int(
            session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        )
        remaining_spools = int(
            session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM pg_catalog.pg_class
                    WHERE relname = 'tmp_single_hard_identifier_candidates'
                    """
                )
            ).scalar_one()
        )

    assert result is not None
    print(
        json.dumps(
            {
                "counts": result.run.counts,
                "candidate_summary": result.run.metadata_json.get("candidate_summary"),
                "activation_preflight": result.run.metadata_json.get("activation_preflight"),
            },
            indent=2,
            sort_keys=True,
        )
    )
    assert result.run.status == RESOLUTION_RUN_COMPLETED
    assert claims_seeded == _EXPECTED_CLAIMS
    assert result.run.counts["identifier_claims_inserted"] == 0
    assert relationships_seeded == _DIRECT_RELATIONSHIPS
    assert result.run.counts["candidates_generated"] == _EXPECTED_PAIRS
    assert result.run.counts["decisions_written"] == _EXPECTED_PAIRS
    assert result.run.counts["auto_merge"] == _EXPECTED_PAIRS - _DIRECT_RELATIONSHIPS
    assert result.run.counts["review"] == _DIRECT_RELATIONSHIPS
    assert result.run.counts["graph_changing_decisions"] == (
        _EXPECTED_PAIRS - _DIRECT_RELATIONSHIPS
    )
    assert result.graph_revision is not None
    assert graph_revision_metadata is not None
    assert graph_revision_metadata["membership_apply_strategy"] == "decision_disjoint_pairs"
    assert remaining_spools == 0
    report = {
        "pairs": _EXPECTED_PAIRS,
        "claims_seeded": claims_seeded,
        "real_warm_claim_certificate": _REAL_WARM_CLAIMS,
        "relationships_held": relationships_seeded,
        "decisions_written": result.run.counts["decisions_written"],
        "graph_changing_decisions": result.run.counts["graph_changing_decisions"],
        "elapsed_sec": round(elapsed, 3),
        "preflight_elapsed_sec": result.run.metadata_json["resolution_stage_timings_sec"][
            "preflight_total"
        ],
        "peak_rss_mib": round(peak_rss_mib(), 1),
        "database_growth_mib": round(
            (database_bytes_after - database_bytes_before) / (1024 * 1024),
            1,
        ),
        "stage_timings_sec": result.run.metadata_json["resolution_stage_timings_sec"],
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    assert report["preflight_elapsed_sec"] < _MAX_PREFLIGHT_SECONDS, report
    assert elapsed < _MAX_TOTAL_SECONDS, report
    assert peak_rss_mib() < _MAX_RSS_MIB, report
