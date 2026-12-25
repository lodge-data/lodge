"""Every statement of the layered merge reaches the large tables through an index.

An early layered merge stalled in the flip: a key
matched with ``IS NOT DISTINCT FROM`` cannot drive an index or a hash join, so
the Main side of each replacement was a sequential scan of every property
value, even with nothing to replace. The fixture here is small, so the
planner would pick a sequential scan for anything; instead each statement the
pre-flip batches, the flip and the restore execute on the large layered tables
is explained, at the moment it runs (its temporary tables exist, its parameters
are bound), with sequential and bitmap scans disabled. A scan of a large table
that is still sequential, or an index scan without an index condition, means
the statement has no index path at all: at production scale it reads the whole
table.

The progress tests pin that the flip and the restore publish a stage per
statement, counted on from what the run already published.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge import execute_branch_run
from backend.modules.project_branches.merge_layered_plan import STAGES
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.layered_merge_foreign import add_foreign_facts
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

BIG_TABLES = frozenset(
    {
        "entities",
        "entity_relationships",
        "entity_identifier_claims",
        "entity_embeddings",
        "ontology_property_provenance",
        "ontology_property_values",
        "entity_timeseries_property_refs",
        "entity_tabular_contributions",
        "asset_edges",
        "asset_unit_provenance",
        "tabular_relationship_bundles",
        "entity_graph_revision_memberships",
    }
)
# Statements run by these modules (and whatever they call) are audited;
# readiness and the registry backfill have their own tests.
_AUDITED = re.compile(
    r"project_branches/(merge_layered_"
    r"(batches|flip|foreign|main_rows|restore|timeseries|recheck|audit|references)"
    r"|merge_tombstones|merge_graph_revisions)\.py$"
)
_DML = re.compile(r"^\s*(SELECT|UPDATE|DELETE|INSERT|WITH)\b", re.IGNORECASE)
_CREATE_AS = re.compile(r"^\s*CREATE TEMP TABLE \S+ (?:ON COMMIT DROP )?AS\b", re.IGNORECASE)
_TABLES = re.compile(r"\b(" + "|".join(sorted(BIG_TABLES)) + r")\b")


@dataclass
class PlanAudit:
    statements: int = 0
    modules: set[str] = field(default_factory=set)
    violations: list[str] = field(default_factory=list)


def _audited_module() -> str | None:
    frame = sys._getframe(2)
    while frame is not None:
        match = _AUDITED.search(frame.f_code.co_filename)
        if match:
            return match.group(1).removeprefix("merge_layered_")
        frame = frame.f_back  # type: ignore[assignment]
    return None


def _hashed_subplans(plan: dict[str, Any]) -> set[str]:
    """Names of subplans the plan evaluates as a hash of their whole result."""

    return set(re.findall(r"hashed (SubPlan \d+)", json.dumps(plan)))


def _scans(node: dict[str, Any], hashed: set[str]) -> Iterator[dict[str, Any]]:
    # A hashed subplan is the planner's pick over its per-row alternative,
    # which probes an index when the correlated condition has one; EXPLAIN
    # shows only the pick, and on a small fixture hashing always wins.
    if node.get("Subplan Name") in hashed:
        return
    if node.get("Relation Name") in BIG_TABLES:
        yield node
    for child in node.get("Plans", []):
        yield from _scans(child, hashed)


def _unindexed(node: dict[str, Any], partial: set[str]) -> bool:
    kind = node["Node Type"]
    if kind == "Seq Scan":
        return True
    # A partial index without an index condition is read whole only when the
    # fixture leaves it (nearly) empty: its predicate, implied by an equality
    # the statement probes with, is what makes it look cheapest here.
    return (
        kind in {"Index Scan", "Index Only Scan"}
        and "Index Cond" not in node
        and node.get("Index Name") not in partial
    )


@contextmanager
def plan_audit(session: Session) -> Iterator[PlanAudit]:
    audit = PlanAudit()
    engine = session.get_bind()
    partial = set(
        session.execute(
            text("SELECT indexrelid::regclass::text FROM pg_index WHERE indpred IS NOT NULL")
        ).scalars()
    )

    def before(conn: Any, cursor: Any, statement: str, parameters: Any, *args: Any) -> None:
        executemany = args[-1]
        statement = _CREATE_AS.sub("", statement)
        if executemany or not _DML.match(statement) or not _TABLES.search(statement):
            return
        module = _audited_module()
        if module is None:
            return
        probe = cursor.connection.cursor()
        try:
            probe.execute("SAVEPOINT plan_audit")
            probe.execute("SET LOCAL enable_seqscan = off; SET LOCAL enable_bitmapscan = off")
            probe.execute("EXPLAIN (FORMAT JSON) " + statement, parameters)
            plan = probe.fetchone()[0][0]["Plan"]
            probe.execute("ROLLBACK TO SAVEPOINT plan_audit")
            probe.execute("RELEASE SAVEPOINT plan_audit")
        finally:
            probe.close()
        audit.statements += 1
        audit.modules.add(module)
        for node in _scans(plan, _hashed_subplans(plan)):
            if _unindexed(node, partial):
                index = f" using {node['Index Name']}" if node.get("Index Name") else ""
                audit.violations.append(
                    f"{module}: {node['Node Type']} on {node['Relation Name']}{index} "
                    f"(filter: {node.get('Filter', '-')}) in {' '.join(statement.split())[:300]}"
                )

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield audit
    finally:
        event.remove(engine, "before_cursor_execute", before)


@pytest.fixture(params=["unnamed viewer", "project owner"], autouse=True)
def reader(request: pytest.FixtureRequest, db_session: Session, project: Project) -> Iterator[None]:
    """Run under the fixture's guest, then as a person who reads the project by ownership.

    The second run evaluates the project-read policy through the readable-projects
    InitPlan instead of its guest branch, with the same plan audit on every statement.
    """
    if request.param == "unnamed viewer":
        yield
        return
    with principal_scope(AccessPrincipal("user", str(project.owner_id))):
        yield


@pytest.fixture
def fixture(db_session: Session, project: Project, admin_user: User) -> Any:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    built = build_layered_merge_fixture(db_session, project)
    # Facts on an untouched Main entity in every promotion policy (D1).
    add_foreign_facts(db_session, built, admin_user.id)
    return built


class _Stopped(Exception):
    pass


def _recorder(published: list[tuple[str, int]]) -> Any:
    def publish(stage: str, completed: int, total: int, records: int) -> None:
        published.append((stage, records))

    return publish


def test_batches_and_flip_reach_the_large_tables_through_indexes_and_publish_each_step(
    db_session: Session, fixture: Any
) -> None:
    # Enough entities that probing a handful of copied rows by id beats a
    # merge join over the whole primary key, as it does at production scale.
    db_session.execute(
        text(
            "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
            "created_at, updated_at) "
            "SELECT gen_random_uuid(), :project, :tenant, 'background', "
            "'Background ' || n, now(), now() FROM generate_series(1, 1000) n"
        ),
        {"project": fixture.project.id, "tenant": fixture.project.tenant_id},
    )
    analyze_table(db_session, "entities")
    # Synthetic background rows exercise planner scale outside the asset registry.
    with schema_owner(db_session):
        db_session.execute(
            text(
                "INSERT INTO asset_edges (id, tenant_id, project_branch_id, upstream_kind, "
                "upstream_id, downstream_kind, downstream_id, edge_type) "
                "SELECT gen_random_uuid(), :tenant, NULL, 'background', gen_random_uuid(), "
                "'background', gen_random_uuid(), 'related' FROM generate_series(1, 1000)"
            ),
            {"tenant": fixture.project.tenant_id},
        )
    analyze_table(db_session, "asset_edges")
    with schema_owner(db_session):
        db_session.execute(
            text(
                "WITH operation AS ("
                "INSERT INTO asset_provenance_operations "
                "(id, project_id, tenant_id, asset_kind, asset_id, operation_type, "
                "origin_class, emitter_kind, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :project, :tenant, 'background', "
                "gen_random_uuid(), 'fixture', 'human_authored', 'system', "
                "now(), now()) RETURNING id"
                ") INSERT INTO asset_unit_provenance "
                "(id, project_id, tenant_id, asset_kind, asset_id, unit_key, "
                "origin_class, operation_id, created_at, updated_at) "
                "SELECT gen_random_uuid(), :project, :tenant, 'background', "
                "gen_random_uuid(), 'background:' || n, 'human_authored', operation.id, "
                "now(), now() FROM operation, generate_series(1, 1000) n"
            ),
            {"project": fixture.project.id, "tenant": fixture.project.tenant_id},
        )
    analyze_table(db_session, "asset_unit_provenance")
    run = claim_merge(db_session, fixture)
    published: list[tuple[str, int]] = []
    with selected_branch_scope(fixture.branch.id):
        # What readiness and earlier attempts already published.
        run.work_units_done = 1_000_000
        db_session.add(run)
        db_session.commit()
        with plan_audit(db_session) as audit:
            execute_branch_run(db_session, run=run, publish_progress=_recorder(published))
    assert {
        "batches",
        "flip",
        "foreign",
        "main_rows",
        "timeseries",
        "recheck",
        "references",
    } <= audit.modules
    assert "merge_tombstones" in audit.modules
    assert audit.statements > 50
    assert not audit.violations, "\n".join(audit.violations)
    stages = [stage for stage, _records in published]
    for expected in (
        "layered_evict_residual",
        "layered_flip.absent_deletions",
        "layered_flip.key_collisions.ontology_entity_contributions",
        "layered_flip.replaced.ontology_property_values.entity_id",
        "layered_flip.replaced_foreign.ontology_property_values.entity_id",
        "layered_flip.replaced_foreign.entity_embeddings.entity_id",
        "layered_evict_registry",
        "layered_flip.join_main",
        "layered_flip.graph_edits",
        "layered_flip.tombstones.entities",
        "layered_flip.by_reference.ontology_projection_runs",
    ):
        assert expected in stages, expected
    layered = [records for stage, records in published if stage.startswith("layered_")]
    # Every layered publish counts on from the run's total, so the progress
    # clock can move; the stage rows themselves only ever add.
    assert layered and min(layered) >= 1_000_000
    assert layered == sorted(layered)
    assert layered[-1] > 1_000_000


def test_restore_reaches_the_large_tables_through_indexes(
    db_session: Session, fixture: Any
) -> None:
    run = claim_merge(db_session, fixture)

    def stop_in_flip() -> None:
        layered = (run.report or {}).get("layered")
        if layered and len(layered["done"]) == len(STAGES):
            raise _Stopped("stopped in the flip")

    with pytest.raises(_Stopped):
        run_merge(db_session, fixture, run=run, checkpoint=stop_in_flip)
    db_session.rollback()
    db_session.refresh(run)
    published: list[tuple[str, int]] = []
    with plan_audit(db_session) as audit:
        fail_branch_run(
            db_session,
            run=run,
            lease_token=run.lease_token,
            message="failed",
            publish_progress=_recorder(published),
        )

    assert audit.modules == {"restore"}
    assert not audit.violations, "\n".join(audit.violations)
    stages = [stage for stage, _records in published]
    assert "layered_restore.labels.entities" in stages
    assert "layered_restore.ledger" in stages
    assert any(stage.startswith("layered_restore.labels.ontology_") for stage in stages)
    records = [records for _stage, records in published]
    assert records == sorted(records)
