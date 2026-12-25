"""Opt-in wall-clock benchmarks for project-branch merge and commit scaling."""

from __future__ import annotations

import os
import uuid
from collections import defaultdict
from time import perf_counter

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branches import commit_staged_changes, enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)

pytestmark = pytest.mark.integration

_ROW_COUNT = int(os.environ.get("LODGE_BRANCH_MERGE_BENCHMARK_ROWS", "10000"))
_PROPERTY_COUNT = int(os.environ.get("LODGE_BRANCH_MERGE_BENCHMARK_PROPERTIES", "0"))
_LEFTOVER_ENTITY_COUNT = int(os.environ.get("LODGE_BRANCH_MERGE_BENCHMARK_LEFTOVER_ENTITIES", "0"))
_MAX_SECONDS = float(os.environ.get("LODGE_BRANCH_MERGE_BENCHMARK_MAX_SECONDS", "30"))
_COMMIT_COUNT = int(os.environ.get("LODGE_BRANCH_COMMIT_BENCHMARK_COMMITS", "20"))
_CHANGES_PER_COMMIT = int(os.environ.get("LODGE_BRANCH_COMMIT_BENCHMARK_CHANGES", "100"))
_COMMIT_MAX_SECONDS = float(os.environ.get("LODGE_BRANCH_COMMIT_BENCHMARK_MAX_SECONDS", "30"))


def _merge_phase(stage: str) -> str:
    if stage == "starting":
        return "readiness"
    if stage.startswith(("detaching_", "purging_")):
        return "cleanup"
    return "promotion"


@pytest.mark.skipif(
    os.environ.get("LODGE_RUN_BRANCH_MERGE_SCALE_TEST") != "1",
    reason="set LODGE_RUN_BRANCH_MERGE_SCALE_TEST=1 for the merge benchmark",
)
def test_graph_heavy_branch_merge_wall_clock(
    db_session: Session,
    project: Project,
) -> None:
    now = utcnow()
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Graph merge scale benchmark",
        clock_at=now,
        status="active",
    )
    source = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Merge benchmark source",
        pg_table_name=f"merge_benchmark_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "name", "type": "text"}],
        row_count=_ROW_COUNT,
        source_filename="merge-benchmark.csv",
    )
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Commit graph benchmark",
        tree_fingerprint=uuid.uuid4().hex,
        seq=1,
    )
    db_session.add(branch)
    db_session.add(source)
    db_session.add(commit)
    db_session.flush()

    entity_table = Entity.__table__
    change_table = ProjectBranchChange.__table__
    entry_table = ProjectBranchCommitEntry.__table__
    entity_values: list[dict[str, object]] = []
    change_values: list[dict[str, object]] = []
    entry_values: list[dict[str, object]] = []
    for index in range(_ROW_COUNT):
        entity_id = uuid.uuid4()
        change_id = uuid.uuid4()
        fingerprint = uuid.uuid4().hex
        name = f"Benchmark entity {index}"
        entity_values.append(
            {
                "id": entity_id,
                "created_at": now,
                "updated_at": now,
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "project_branch_id": branch.id,
                "entity_type": "benchmark_entity",
                "canonical_name": name,
                "aliases": [name],
                "properties": {"benchmark_index": index},
                "mention_count": 1,
                "source_documents": [],
                "context_summary": "",
                "source_asset_kind": "datatable",
                "source_asset_id": source.id,
                "review_status": "accepted",
            }
        )
        # Repeated materializations update branch-owned rows without changing
        # their stable ids. Production graph commits are a mix of these and
        # first-pass creates; both must stay on the set-based path.
        change_type = "updated" if index % 2 else "created"
        ledger = {
            "created_at": now,
            "updated_at": now,
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "branch_id": branch.id,
            "resource_kind": "entity",
            "resource_id": entity_id,
            "logical_resource_id": entity_id,
            "display_name": name,
            "change_type": change_type,
            "details": {},
        }
        change_values.append(
            {
                **ledger,
                "id": change_id,
                "staged": False,
                "after_fingerprint": fingerprint,
                "committed_fingerprint": fingerprint,
            }
        )
        entry_values.append(
            {
                **ledger,
                "id": uuid.uuid4(),
                "commit_id": commit.id,
                "fingerprint": fingerprint,
            }
        )
    for index in range(_ROW_COUNT, _ROW_COUNT + _LEFTOVER_ENTITY_COUNT):
        name = f"Uncommitted benchmark entity {index}"
        entity_values.append(
            {
                "id": uuid.uuid4(),
                "created_at": now,
                "updated_at": now,
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "project_branch_id": branch.id,
                "entity_type": "benchmark_entity",
                "canonical_name": name,
                "aliases": [name],
                "properties": {"benchmark_index": index},
                "mention_count": 1,
                "source_documents": [],
                "context_summary": "",
                "source_asset_kind": "datatable",
                "source_asset_id": source.id,
                "review_status": "accepted",
            }
        )
    copy_insert_values(db_session, table=entity_table, values=entity_values)
    copy_insert_values(db_session, table=change_table, values=change_values)
    copy_insert_values(db_session, table=entry_table, values=entry_values)
    if _PROPERTY_COUNT:
        db_session.execute(
            text(
                """
                INSERT INTO ontology_property_values (
                    id, created_at, updated_at, tenant_id, project_id,
                    project_branch_id, target_kind, entity_id, property_name,
                    value_type, raw_text, value_text, parse_status
                )
                SELECT gen_random_uuid(), :now, :now, entity.tenant_id,
                       entity.project_id, entity.project_branch_id, 'entity', entity.id,
                       'property_' || property.index::text, 'string',
                       'value_' || property.index::text, 'value_' || property.index::text,
                       'parsed'
                FROM entities AS entity
                CROSS JOIN generate_series(1, :property_count) AS property(index)
                WHERE entity.project_branch_id = :branch_id
                """
            ),
            {
                "now": now,
                "property_count": _PROPERTY_COUNT,
                "branch_id": branch.id,
            },
        )
    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None and claimed.lease_token is not None

    started = perf_counter()
    query_started: dict[int, float] = {}
    slow_queries: list[tuple[float, str]] = []
    query_count = 0
    query_seconds = 0.0
    phase_query_count: dict[str, int] = defaultdict(int)
    phase_query_seconds: dict[str, float] = defaultdict(float)
    engine = db_session.get_bind()
    stage_started = started
    last_stage = "starting"

    def before_query(conn, cursor, statement, parameters, context, executemany) -> None:
        query_started[id(context)] = perf_counter()

    def after_query(conn, cursor, statement, parameters, context, executemany) -> None:
        nonlocal query_count, query_seconds
        duration = perf_counter() - query_started.pop(id(context))
        query_count += 1
        query_seconds += duration
        phase = _merge_phase(last_stage)
        phase_query_count[phase] += 1
        phase_query_seconds[phase] += duration
        if duration >= 0.05:
            slow_queries.append((duration, " ".join(statement.split())[:240]))

    event.listen(engine, "before_cursor_execute", before_query)
    event.listen(engine, "after_cursor_execute", after_query)
    stage_seconds: dict[str, float] = defaultdict(float)

    def report_progress(stage: str, completed: int, total: int, records: int) -> None:
        nonlocal stage_started, last_stage
        if stage != last_stage:
            now = perf_counter()
            stage_seconds[last_stage] += now - stage_started
            stage_started = now
            last_stage = stage

    try:
        report = execute_branch_run(db_session, run=claimed, publish_progress=report_progress)
    finally:
        event.remove(engine, "before_cursor_execute", before_query)
        event.remove(engine, "after_cursor_execute", after_query)
    elapsed = perf_counter() - started
    stage_seconds[last_stage] += perf_counter() - stage_started
    phase_seconds: dict[str, float] = defaultdict(float)
    for stage, seconds in stage_seconds.items():
        phase_seconds[_merge_phase(stage)] += seconds
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )
    print(
        {
            "rows": _ROW_COUNT,
            "properties_per_row": _PROPERTY_COUNT,
            "leftover_entities": _LEFTOVER_ENTITY_COUNT,
            "elapsed_sec": round(elapsed, 3),
            "query_count": query_count,
            "query_seconds": round(query_seconds, 3),
            "phase_seconds": {phase: round(seconds, 3) for phase, seconds in phase_seconds.items()},
            "phase_queries": {
                phase: {
                    "count": phase_query_count[phase],
                    "seconds": round(phase_query_seconds[phase], 3),
                }
                for phase in ("readiness", "promotion", "cleanup")
            },
            "cleanup_stages": sum(
                stage.startswith(("detaching_", "purging_")) for stage in stage_seconds
            ),
            "promoted": report["promoted"],
            "facts": report["entity_facts"],
        }
    )
    print({"slow_queries": sorted(slow_queries, reverse=True)[:10]})
    assert report["promoted"] == {"entity": _ROW_COUNT}
    assert report["purge"]["deleted_rows"]["entities"] == _LEFTOVER_ENTITY_COUNT
    assert elapsed < _MAX_SECONDS


@pytest.mark.skipif(
    os.environ.get("LODGE_RUN_BRANCH_COMMIT_SCALE_TEST") != "1",
    reason="set LODGE_RUN_BRANCH_COMMIT_SCALE_TEST=1 for the commit benchmark",
)
def test_cumulative_branch_commit_tree_wall_clock(
    db_session: Session,
    project: Project,
) -> None:
    """Measure the write amplification of cumulative commit-tree snapshots."""

    now = utcnow()
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Commit tree scale benchmark",
        clock_at=now,
        status="active",
    )
    db_session.add(branch)
    db_session.flush()

    engine = db_session.get_bind()
    query_started: dict[int, float] = {}
    query_count = 0
    query_seconds = 0.0

    def before_query(conn, cursor, statement, parameters, context, executemany) -> None:
        query_started[id(context)] = perf_counter()

    def after_query(conn, cursor, statement, parameters, context, executemany) -> None:
        nonlocal query_count, query_seconds
        query_count += 1
        query_seconds += perf_counter() - query_started.pop(id(context))

    event.listen(engine, "before_cursor_execute", before_query)
    event.listen(engine, "after_cursor_execute", after_query)
    commit_seconds: list[float] = []
    started = perf_counter()
    try:
        for commit_index in range(_COMMIT_COUNT):
            change_values: list[dict[str, object]] = []
            for change_index in range(_CHANGES_PER_COMMIT):
                resource_id = uuid.uuid4()
                fingerprint = uuid.uuid4().hex
                change_values.append(
                    {
                        "id": uuid.uuid4(),
                        "created_at": now,
                        "updated_at": now,
                        "tenant_id": project.tenant_id,
                        "project_id": project.id,
                        "branch_id": branch.id,
                        "resource_kind": "entity",
                        "resource_id": resource_id,
                        "logical_resource_id": resource_id,
                        "display_name": (f"Commit {commit_index} benchmark entity {change_index}"),
                        "change_type": "created",
                        "staged": True,
                        "after_fingerprint": fingerprint,
                        "staged_fingerprint": fingerprint,
                        "details": {},
                    }
                )
            copy_insert_values(
                db_session,
                table=ProjectBranchChange.__table__,
                values=change_values,
            )
            commit_started = perf_counter()
            commit_staged_changes(
                db_session,
                branch=branch,
                actor_id=None,
                message=f"Benchmark commit {commit_index}",
            )
            commit_seconds.append(perf_counter() - commit_started)
    finally:
        event.remove(engine, "before_cursor_execute", before_query)
        event.remove(engine, "after_cursor_execute", after_query)
    elapsed = perf_counter() - started

    total_resources = _COMMIT_COUNT * _CHANGES_PER_COMMIT
    expected_entries = _CHANGES_PER_COMMIT * _COMMIT_COUNT * (_COMMIT_COUNT + 1) // 2
    actual_entries = db_session.execute(
        text("SELECT count(*) FROM project_branch_commit_entries WHERE branch_id = :branch_id"),
        params={"branch_id": branch.id},
    ).scalar_one()
    print(
        {
            "commits": _COMMIT_COUNT,
            "changes_per_commit": _CHANGES_PER_COMMIT,
            "head_resources": total_resources,
            "stored_commit_entries": int(actual_entries),
            "write_amplification": round(int(actual_entries) / total_resources, 2),
            "elapsed_sec": round(elapsed, 3),
            "first_commit_sec": round(commit_seconds[0], 3),
            "last_commit_sec": round(commit_seconds[-1], 3),
            "query_count": query_count,
            "query_seconds": round(query_seconds, 3),
        }
    )
    assert int(actual_entries) == expected_entries
    assert elapsed < _COMMIT_MAX_SECONDS
