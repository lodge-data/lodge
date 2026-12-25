"""Instrumentation shared by the opt-in full-preflight benchmark."""

from __future__ import annotations

import platform
import resource
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Iterator

from sqlalchemy import func, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.identity_resolution.types import IDENTITY_NAMESPACE_CHANGED_EVENT


def property_mappings(prefix: str, count: int) -> list[dict[str, str]]:
    return [
        {"property": f"{prefix}_{index}", "column": f"{prefix}_{index}", "type": "string"}
        for index in range(1, count + 1)
    ]


def seed_production_branch_ledger(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID,
    ledger_rows: int,
) -> None:
    """Reproduce the branch-overlay lookup pressure present in production."""

    session.execute(
        text(
            """
            WITH existing_ledger AS (
              SELECT count(*)::integer AS rows
              FROM project_branch_changes
              WHERE branch_id = :branch_id
            ), branch_entities AS MATERIALIZED (
              SELECT id, row_number() OVER (ORDER BY id) AS ordinal
              FROM entities
              WHERE project_id = :project_id
                AND project_branch_id = :branch_id
                AND entity_type = 'game'
            ), ledger AS (
              SELECT
                ordinal,
                'entity'::text AS resource_kind,
                id AS resource_id,
                id AS logical_resource_id
              FROM branch_entities
              UNION ALL
              SELECT
                value + (SELECT count(*) FROM branch_entities),
                'relationship',
                md5(CAST(:branch_id AS text) || '-ledger-resource-' || value::text)::uuid,
                md5(CAST(:branch_id AS text) || '-ledger-logical-' || value::text)::uuid
              FROM generate_series(
                1,
                GREATEST(
                  :ledger_rows
                    - (SELECT rows FROM existing_ledger)
                    - (SELECT count(*) FROM branch_entities),
                  0
                )
              ) value
            )
            INSERT INTO project_branch_changes (
              id, created_at, updated_at, tenant_id, project_id, branch_id,
              resource_kind, resource_id, logical_resource_id, display_name,
              change_type, staged, details
            )
            SELECT
              md5(CAST(:branch_id AS text) || '-ledger-change-' || ordinal::text)::uuid,
              now(), now(), NULL::uuid,
              :project_id, :branch_id, resource_kind, resource_id,
              logical_resource_id, 'benchmark-' || ordinal::text,
              'created', false, '{}'::jsonb
            FROM ledger
            """
        ),
        {
            "project_id": project_id,
            "branch_id": branch_id,
            "ledger_rows": ledger_rows,
        },
    )


@dataclass(frozen=True)
class ClaimOutputSummary:
    counts: tuple[int, ...]
    contribution_count: int
    event_payloads: tuple[dict[str, Any], ...]


def load_claim_output_summary(
    engine: Engine,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID,
    namespace: str,
) -> ClaimOutputSummary:
    with selected_branch_scope(branch_id), Session(engine) as session:
        row = session.execute(
            text(
                """
                SELECT count(*)::bigint,
                       count(*) FILTER (WHERE project_branch_id = :branch_id)::bigint,
                       count(*) FILTER (
                         WHERE metadata_json->>'source_path' = '_tabular.identity.gameid'
                           AND metadata_json->>'source'
                                 = 'entity.properties.contract_identity'
                       )::bigint,
                       count(*) FILTER (
                         WHERE normalized_value = lower(raw_value)
                           AND normalized_value ~ '^[0-9]+$'
                       )::bigint,
                       count(DISTINCT projection_run_id)::bigint,
                       count(DISTINCT normalized_value)::bigint
                FROM entity_identifier_claims
                WHERE project_id = :project_id
                  AND entity_type_name = 'game'
                  AND namespace_name = :namespace
                  AND revoked_at IS NULL
                """
            ),
            {"project_id": project_id, "branch_id": branch_id, "namespace": namespace},
        ).one()
        contribution_count = int(
            session.exec(
                select(func.count(col(OntologyEntityContribution.id))).where(
                    col(OntologyEntityContribution.project_id) == project_id
                )
            ).one()
            or 0
        )
        events = session.exec(
            select(DomainEvent)
            .where(col(DomainEvent.project_id) == project_id)
            .where(col(DomainEvent.verb) == IDENTITY_NAMESPACE_CHANGED_EVENT)
        ).all()
    return ClaimOutputSummary(
        counts=tuple(int(value) for value in row),
        contribution_count=contribution_count,
        event_payloads=tuple(event.payload for event in events),
    )


class QueryTelemetry:
    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)
        self.seconds: dict[str, float] = defaultdict(float)
        self.slowest: list[tuple[float, str, str]] = []
        self.claim_insert_statement: str | None = None
        self.claim_insert_params = None
        self.warm_coverage_statement: str | None = None
        self.warm_coverage_params = None

    def before(self, _conn, _cursor, _statement, _params, context, _many) -> None:
        context._full_preflight_started = perf_counter()

    def after(self, _conn, _cursor, statement, _params, context, _many) -> None:
        category = query_category(statement)
        elapsed = perf_counter() - context._full_preflight_started
        self.counts[category] += 1
        self.seconds[category] += elapsed
        normalized = " ".join(statement.split())
        self.slowest.append((elapsed, category, normalized[:240]))
        self.slowest.sort(reverse=True)
        del self.slowest[10:]
        if category == "claim_insert" and self.claim_insert_statement is None:
            self.claim_insert_statement = statement
            self.claim_insert_params = _params
        if "visible_entity_certificates AS MATERIALIZED" in statement:
            self.warm_coverage_statement = statement
            self.warm_coverage_params = _params

    def explain_claim_insert(self, engine: Engine) -> dict[str, object]:
        assert self.claim_insert_statement is not None
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                explained = connection.exec_driver_sql(
                    "EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) " + self.claim_insert_statement,
                    self.claim_insert_params,
                ).scalar_one()
            finally:
                transaction.rollback()
        payload = explained[0]
        plan = payload["Plan"]
        nodes = list(_walk_plan(plan))
        return {
            "execution_time_ms": payload["Execution Time"],
            "planning_time_ms": payload["Planning Time"],
            "temp_read_blocks": sum(int(node.get("Temp Read Blocks", 0)) for node in nodes),
            "temp_written_blocks": sum(int(node.get("Temp Written Blocks", 0)) for node in nodes),
            "entity_scan_nodes": sum(node.get("Relation Name") == "entities" for node in nodes),
            "node_types": sorted({str(node["Node Type"]) for node in nodes}),
        }

    def explain_warm_coverage(self, engine: Engine) -> dict[str, object]:
        assert self.warm_coverage_statement is not None
        with engine.connect() as connection:
            explained = connection.exec_driver_sql(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + self.warm_coverage_statement,
                self.warm_coverage_params,
            ).scalar_one()
        payload = explained[0]
        nodes = list(_walk_plan(payload["Plan"]))
        return {
            "execution_time_ms": payload["Execution Time"],
            "temp_read_blocks": sum(int(node.get("Temp Read Blocks", 0)) for node in nodes),
            "temp_written_blocks": sum(int(node.get("Temp Written Blocks", 0)) for node in nodes),
            "node_types": sorted({str(node["Node Type"]) for node in nodes}),
            "plans": [
                {
                    "node": node["Node Type"],
                    "relation": node.get("Relation Name"),
                    "actual_rows": node.get("Actual Rows"),
                    "loops": node.get("Actual Loops"),
                    "filter": node.get("Filter"),
                    "index": node.get("Index Name"),
                }
                for node in nodes
            ],
        }


def _walk_plan(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield plan
    for child in plan.get("Plans", []):
        yield from _walk_plan(child)


def query_category(statement: str) -> str:
    normalized = " ".join(statement.lower().split())
    if normalized.startswith("analyze "):
        return "analyze"
    if normalized.startswith("vacuum "):
        return "postcommit_vacuum"
    for category, marker in (
        ("claim_insert", "insert into entity_identifier_claims"),
        ("claim_read", "from entity_identifier_claims"),
        ("entity_read", "from entities"),
        ("candidate_read", "from entity_resolution_candidates"),
        ("decision_read", "from entity_resolution_decisions"),
        ("graph_revision", "entity_graph_revision"),
        ("progress", "update entity_resolution_runs"),
        ("event", "domain_events"),
    ):
        if marker in normalized:
            return category
    return "other"


def peak_rss_mib() -> float:
    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    divisor = 1024 * 1024 if platform.system() == "Darwin" else 1024
    return value / divisor


def build_full_preflight_report(
    *,
    main_rows: int,
    branch_rows: int,
    claims_inserted: int,
    elapsed: float,
    warm_elapsed: float,
    stage_timings: dict[str, float],
    postcommit_maintenance_sec: float | None,
    telemetry: QueryTelemetry,
    warm_telemetry: QueryTelemetry,
) -> tuple[dict[str, object], float]:
    peak_rss = peak_rss_mib()
    report: dict[str, object] = {
        "rows": {"main": main_rows, "branch": branch_rows, "total": main_rows + branch_rows},
        "mapping_properties": {"main": 17, "branch": 74},
        "claims_inserted": claims_inserted,
        "wall_elapsed_sec": round(elapsed, 3),
        "warm_wall_elapsed_sec": round(warm_elapsed, 3),
        "peak_rss_mib": round(peak_rss, 1),
        "stage_timings_sec": stage_timings,
        "postcommit_maintenance_sec": postcommit_maintenance_sec,
        "query_counts": dict(sorted(telemetry.counts.items())),
        "query_seconds": {key: round(value, 3) for key, value in sorted(telemetry.seconds.items())},
        "warm_query_seconds": {
            key: round(value, 3) for key, value in sorted(warm_telemetry.seconds.items())
        },
        "warm_slowest_queries": [
            {
                "seconds": round(seconds, 3),
                "category": category,
                "statement": statement,
            }
            for seconds, category, statement in warm_telemetry.slowest
        ],
    }
    return report, peak_rss


@contextmanager
def independent_session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
