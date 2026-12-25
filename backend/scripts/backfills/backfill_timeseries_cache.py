"""Pack existing time-series refs into the read cache.

Normalized source caches commit bounded batches and reuse fresh cache rows on
restart. Legacy mappings checkpoint reference pages. Cache freshness is tied
to the source transaction and published property definitions.

Usage:
    python -m backend.scripts.backfills.backfill_timeseries_cache --project-id <uuid> \
        [--branch-id <uuid>] [--mapping-id <uuid>] [--dry-run]
"""

from __future__ import annotations

import argparse
import logging
import time
import uuid

from sqlalchemy import func, select
from sqlmodel import Session, col

from backend.api.deps import set_session_factory
from backend.core.db.session import set_control_session_factory
from backend.core.ontology.branch_scope import exact_branch_scope_clause, selected_branch_scope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRefCoverage as Coverage,
)
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import can_repair_cache
from backend.modules.ontology.timeseries.cache_completion import record_cache_completion
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def _mappings(session: Session, *, project_id: uuid.UUID, mapping_id: uuid.UUID | None):
    """Mappings that own time-series refs, widest first.

    Widest first so the run that dominates wall time starts immediately and a
    failure late in the list has already delivered the biggest win.
    """
    coverage_query = select(
        col(Coverage.mapping_id), col(Coverage.source_count) * col(Coverage.definition_count)
    ).where(
        col(Coverage.project_id) == project_id,
        exact_branch_scope_clause(Coverage),
    )
    if mapping_id is not None:
        coverage_query = coverage_query.where(col(Coverage.mapping_id) == mapping_id)
    normalized = list(session.execute(coverage_query))
    statement = (
        select(col(EntityTimeSeriesPropertyRef.mapping_id), func.count())
        .where(
            col(EntityTimeSeriesPropertyRef.project_id) == project_id,
            exact_branch_scope_clause(EntityTimeSeriesPropertyRef),
            col(EntityTimeSeriesPropertyRef.mapping_id).not_in([row[0] for row in normalized]),
        )
        .group_by(col(EntityTimeSeriesPropertyRef.mapping_id))
        .order_by(func.count().desc())
    )
    if mapping_id is not None:
        statement = statement.where(col(EntityTimeSeriesPropertyRef.mapping_id) == mapping_id)
    return sorted([*normalized, *session.execute(statement)], key=lambda row: row[1], reverse=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    parser.add_argument("--branch-id", type=uuid.UUID, default=None)
    parser.add_argument(
        "--mapping-id",
        type=uuid.UUID,
        default=None,
        help="Rebuild one mapping instead of every mapping in the project.",
    )
    parser.add_argument(
        "--tenant-id",
        type=uuid.UUID,
        default=None,
        help="Tenant recorded on the cached rows.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List the mappings and ref counts without reading or writing.",
    )
    args = parser.parse_args()
    logger = logging.getLogger("backend.modules.ontology.timeseries")
    logger.setLevel(logging.INFO)
    logger.addHandler(logging.StreamHandler())

    engine = create_ontology_cli_engine()
    # Reading a DataTable goes through the metering layer, which opens its own
    # session via get_session(). Unlike the other backfills -- which only touch
    # Postgres rows -- this one reads object storage, so without a configured
    # factory every blob read fails as BlobUnavailableError and the real cause
    # ("Session factory not configured") is buried in the server log.
    set_session_factory(lambda: Session(engine))
    # A single-threaded tool: its control work can share the one engine.
    set_control_session_factory(lambda: Session(engine))
    with Session(engine) as session, selected_branch_scope(args.branch_id):
        targets = _mappings(session, project_id=args.project_id, mapping_id=args.mapping_id)
        if not targets:
            print("No time-series mappings found for that project.")
            return
        print("%d mapping(s) to rebuild:" % len(targets))
        for mapping_id, refs in targets:
            print("  %s  %s refs" % (mapping_id, f"{refs:,}"))
        if args.dry_run:
            return

        failures = 0
        total_rows = total_obs = total_missing = 0
        for index, (mapping_id, refs) in enumerate(targets, start=1):
            started = time.time()
            print(
                "\n[%d/%d] mapping %s (%s refs)" % (index, len(targets), mapping_id, f"{refs:,}"),
                flush=True,
            )

            def checkpoint(processed, total, written):
                session.commit()
                print(
                    f"  {processed:,}/{total if total is not None else '?'} input buckets checked; "
                    f"{written:,} cache rows written; {time.time() - started:.1f}s",
                    flush=True,
                )

            try:
                result = rebuild_cache_for_mapping(
                    session,
                    mapping_id=mapping_id,
                    tenant_id=args.tenant_id,
                    now=utcnow(),
                    checkpoint=checkpoint,
                )
                mapping = session.get(TabularOntologyMapping, mapping_id)
                if mapping is not None:
                    table = session.get(DataTable, mapping.datatable_id)
                    latest = (
                        session.execute(
                            select(TabularOntologyMaterializationRun)
                            .where(
                                TabularOntologyMaterializationRun.mapping_id == mapping_id,
                                exact_branch_scope_clause(TabularOntologyMaterializationRun),
                            )
                            .order_by(col(TabularOntologyMaterializationRun.created_at).desc())
                            .limit(1)
                        )
                        .scalars()
                        .first()
                    )
                    if (
                        latest is not None
                        and table is not None
                        and can_repair_cache(latest, mapping=mapping, datatable=table)
                    ):
                        record_cache_completion(session, mapping=mapping, run=latest, result=result)
            except Exception as exc:  # keep going: one bad mapping is not the run
                failures += 1
                session.rollback()
                # Print the cause chain. The storage layer deliberately keeps
                # its caller-facing message generic so internals never reach an
                # HTTP body, which for an operator running this by hand means
                # the actual reason sits only in the server log.
                print("  FAILED: %s: %s" % (type(exc).__name__, exc), flush=True)
                cause = exc.__cause__ or exc.__context__
                depth = 0
                while cause is not None and depth < 5:
                    print("    caused by: %s: %s" % (type(cause).__name__, cause), flush=True)
                    cause = cause.__cause__ or cause.__context__
                    depth += 1
                continue
            session.commit()
            total_rows += result.rows_written
            total_obs += result.observations
            total_missing += result.refs_without_rows
            print(
                "  %s rows, %s observations, %s refs without rows in %.1f s"
                % (
                    f"{result.rows_written:,}",
                    f"{result.observations:,}",
                    f"{result.refs_without_rows:,}",
                    time.time() - started,
                ),
                flush=True,
            )
        print(
            "\nTotal: %s cached rows, %s observations, %s refs without source rows"
            % (f"{total_rows:,}", f"{total_obs:,}", f"{total_missing:,}")
        )

        if failures:
            raise SystemExit(f"{failures} time-series mapping backfill(s) failed")


if __name__ == "__main__":
    main()
