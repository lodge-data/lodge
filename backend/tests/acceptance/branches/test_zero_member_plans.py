"""With zero merged members, Main's reads work as they did before layered Main.

Nearly every project has no merged branch. For them the membership arm of
``main_owned_sql`` (``project_branch_id IS NULL OR ... = ANY(members)``, the
member ``IN`` arm of ``main_arms_sql``, the namespace array) must cost nothing.

The Main view of the scenario (before its merge, so ``project_main_members``
is empty, while the branch holds rows) is read twice through the app's
endpoints, recording every statement on a layered table: once as shipped and
once with the layered builders switched off (``_in_place`` false and Main's
namespace the zero UUID alone), which is the plain ``IS NULL`` SQL Main issued
before layered Main. SQL a module composed at import keeps its arm in both.

- answers match: both runs answer identically.
- rows read match: paired statement by statement, each layered read touches
  no more of the active branch's rows, in any layered table, than its
  baseline twin. A plan's rows are counted by ``EXPLAIN ANALYZE`` on the
  scenario's analyzed rows (sequential scans off, as at scale), once as they
  are and once with the branch's rows
  deleted in a savepoint; the planner cannot see the deletion, so both runs
  execute the same plan, and the difference is the branch rows it read and
  filtered out. On a fixture this small the planner's join order is noise
  (which Main row a semi-join probes first); reading another branch's rows is
  the cost that grows with the branch.
"""

from __future__ import annotations

import difflib
import gc
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology import branch_visibility
from backend.core.project_branches.contract_tables import LAYERED_TABLES, MAIN_NAMESPACE_ID
from backend.tests.acceptance.branches.scenario import Scenario
from backend.tests.acceptance.branches.views import capture, differences, normalized
from backend.tests.support.owner_privileges import schema_owner


@contextmanager
def _recorded(session: Session) -> Iterator[list[tuple[str, Any]]]:
    statements: list[tuple[str, Any]] = []
    connection = session.connection()

    def record(_conn, _cursor, statement, parameters, _context, executemany) -> None:
        head = statement.lstrip()[:6].upper()
        if (
            not executemany
            and head in {"SELECT", "WITH S", "WITH R", "(SELEC"}
            and any(table in statement for table in LAYERED_TABLES)
        ):
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(connection, "before_cursor_execute", record)


_ROW_COUNTS = ("Actual Rows", "Rows Removed by Filter", "Rows Removed by Index Recheck")


def _branch_rows_examined(
    session: Session, statements: list[tuple[str, Any]], branch_id: Any
) -> list[dict[str, int]]:
    """Rows of branch ``branch_id`` each statement's plan reads, per layered table.

    One savepoint hides the branch for every statement: each delete checks row
    security on every branch row, too slow to repeat per statement.
    """

    examined = [_rows_examined(session, sql, parameters) for sql, parameters in statements]
    connection = session.connection()
    hidden = connection.begin_nested()
    try:
        # Without triggers or foreign-key checks: the rows only need to be
        # invisible to the next plan, and the savepoint puts them back.
        with schema_owner(connection):
            connection.exec_driver_sql("SET LOCAL session_replication_role = replica")
        for table in LAYERED_TABLES:
            connection.execute(
                text(f"DELETE FROM {table} WHERE project_branch_id = :branch"),
                {"branch": branch_id},
            )
        without_branch = [
            _rows_examined(session, sql, parameters) for sql, parameters in statements
        ]
    finally:
        hidden.rollback()
    return [
        {
            relation: rows - hidden_rows.get(relation, 0)
            for relation, rows in all_rows.items()
            if rows > hidden_rows.get(relation, 0)
        }
        for all_rows, hidden_rows in zip(examined, without_branch, strict=True)
    ]


def _rows_examined(session: Session, statement: str, parameters: Any) -> dict[str, int]:
    """Rows each layered table's scans actually read, from ``EXPLAIN ANALYZE``.

    Counts what a scan returned plus what its filters and rechecks threw away,
    times its loops: the rows the statement touched, whatever plan it chose.
    """

    examined: dict[str, int] = {}

    def walk(node: dict[str, Any], heap: str | None) -> None:
        relation = node.get("Relation Name") or heap
        if relation in LAYERED_TABLES and "Scan" in node["Node Type"]:
            rows = sum(int(node.get(key, 0)) for key in _ROW_COUNTS)
            examined[relation] = examined.get(relation, 0) + rows * int(node.get("Actual Loops", 1))
        for child in node.get("Plans", []):
            walk(child, relation if node["Node Type"] == "Bitmap Heap Scan" else None)

    plan = (
        session.connection()
        .exec_driver_sql(
            "EXPLAIN (ANALYZE, TIMING OFF, SUMMARY OFF, FORMAT JSON) " + statement, parameters
        )
        .scalar_one()
    )
    walk((json.loads(plan) if isinstance(plan, str) else plan)[0]["Plan"], None)
    return examined


def _read_main(
    client: TestClient, session: Session, scenario: Scenario
) -> tuple[dict[str, Any], list[tuple[str, Any]]]:
    session.expire_all()
    # The identity map holds rows weakly, so whether a later ``session.get``
    # finds a row or reads it again depends on when the cycle collector runs.
    # Hold collection off so both runs issue the same statements.
    gc.collect()
    gc.disable()
    try:
        with _recorded(session) as statements:
            view = capture(client, scenario, branch=False)
    finally:
        gc.enable()
    return normalized(view, scenario, branch=False), statements


def _never_in_place(_table: str | None) -> bool:
    return False


@pytest.fixture
def zero_member_reads(
    admin_client: TestClient, db_session: Session, branch_built: Scenario
) -> SimpleNamespace:
    """Main's view read as shipped and as before layered Main, with zero members."""

    members = db_session.execute(text("SELECT count(*) FROM project_main_members")).scalar_one()
    assert members == 0
    indexes = dict(
        db_session.execute(
            text(
                "SELECT c.relname, i.indisvalid FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname IN "
                "('ix_entities_project_tenant_branch_visibility', "
                "'ix_ontology_prop_values_project_property_branch')"
            )
        ).all()
    )
    assert indexes == {
        "ix_entities_project_tenant_branch_visibility": True,
        "ix_ontology_prop_values_project_property_branch": True,
    }
    # Reads refresh stale profiles; warm them so both recorded runs read alike.
    capture(admin_client, branch_built, branch=False)
    layered_view, layered = _read_main(admin_client, db_session, branch_built)
    with pytest.MonkeyPatch.context() as before_layered_main:
        before_layered_main.setattr(branch_visibility, "_in_place", _never_in_place)
        before_layered_main.setattr(
            branch_visibility, "MAIN_NAMESPACE_IDS_SQL", f"ARRAY['{MAIN_NAMESPACE_ID}'::uuid]"
        )
        baseline_view, baseline = _read_main(admin_client, db_session, branch_built)
    # SQL composed at import time keeps its member arm in both runs (and so
    # plans alike); everything built per call drops it in the baseline.
    with_arm = [sum("project_main_members" in sql for sql, _ in run) for run in (baseline, layered)]
    assert with_arm[0] < with_arm[1], with_arm
    return SimpleNamespace(
        branch_id=branch_built.branch.id,
        layered_view=layered_view,
        layered=layered,
        baseline_view=baseline_view,
        baseline=baseline,
    )


def test_zero_member_plans_match(
    zero_member_reads: SimpleNamespace, db_session: Session, subtests: Any
) -> None:
    reads = zero_member_reads
    with subtests.test(msg="answers match"):
        found = differences(reads.baseline_view, reads.layered_view, sorted(reads.baseline_view))
        assert not found, "zero members changed what Main reads:\n" + "\n".join(found[:40])
    with subtests.test(msg="rows read match"):
        regressions = _rows_read_regressions(
            db_session, reads.baseline, reads.layered, reads.branch_id
        )
        assert not regressions, "with zero members Main reads more rows:\n" + "\n".join(regressions)


def test_member_relationships_probe_endpoint_ids(
    zero_member_reads: SimpleNamespace, db_session: Session
) -> None:
    """Bounded relationship reads must not scan a project's other branch endpoints.

    Row-count comparisons alone can miss a merge scan when random UUID order
    happens to put the requested Main endpoint before every branch endpoint.
    Check the executed plan's index bounds as well as the observed row counts.
    """
    for table in sorted({*LAYERED_TABLES, "project_main_members"}):
        analyze_table(db_session, table)
    connection = db_session.connection()
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    connection.exec_driver_sql("SET LOCAL enable_bitmapscan = off")
    probes = []

    def inspect(node: dict[str, Any]) -> None:
        if node.get("Relation Name") == "entities":
            condition = node.get("Index Cond", "")
            assert re.search(r"(?<![a-zA-Z_])id\s*=", condition), node
            probes.append(condition)
        for child in node.get("Plans", []):
            inspect(child)

    for statement, parameters in zero_member_reads.layered:
        if "candidate_relationships AS" not in statement or not any(
            f"r.{endpoint} = ANY(ARRAY(SELECT entity_id FROM entity_members))" in statement
            for endpoint in ("from_entity_id", "to_entity_id")
        ):
            continue
        plan = connection.exec_driver_sql(
            "EXPLAIN (ANALYZE, TIMING OFF, SUMMARY OFF, FORMAT JSON) " + statement,
            parameters,
        ).scalar_one()
        inspect((json.loads(plan) if isinstance(plan, str) else plan)[0]["Plan"])
    assert probes, "the scenario must exercise member-bounded relationship reads"


def _rows_read_regressions(
    session: Session,
    baseline: list[tuple[str, Any]],
    layered: list[tuple[str, Any]],
    branch_id: Any,
) -> list[str]:
    # Plan from this scenario's own rows, whatever an earlier test or a fresh
    # schema left in the statistics (ANALYZE runs, and rolls back, in the test).
    for table in sorted({*LAYERED_TABLES, "project_main_members"}):
        analyze_table(session, table)
    # Plan as at scale, where no Main read scans a whole layered table: on a
    # few rows a sequential scan is cheapest and reads every branch's rows
    # whatever the predicate, so only an index scan shows whether the
    # predicate keeps a read on Main's rows. Bitmap heap scans can switch
    # between project-wide and branch indexes on this small fixture, making
    # the paired row counts depend on planner tie-breaking.
    session.connection().exec_driver_sql("SET LOCAL enable_seqscan = off")
    session.connection().exec_driver_sql("SET LOCAL enable_bitmapscan = off")
    pairs = [
        (before, after)
        for before, after in _paired(baseline, layered)
        # The same statement (composed at import) reads the same rows.
        if before is None or baseline[before] != layered[after]
    ]
    read_before = [before for before, _ in pairs if before is not None]
    examined = _branch_rows_examined(
        session,
        [baseline[index] for index in read_before] + [layered[after] for _, after in pairs],
        branch_id,
    )
    base_rows = dict(zip(read_before, examined[: len(read_before)], strict=True))
    regressions = []
    for (before, after), after_rows in zip(pairs, examined[len(read_before) :], strict=True):
        base = base_rows[before] if before is not None else {}
        for relation, rows in sorted(after_rows.items()):
            if rows > base.get(relation, 0):
                statement = " ".join(layered[after][0].split())
                regressions.append(
                    f"{relation}: {rows} branch rows read, {base.get(relation, 0)} before; "
                    f"in: {statement[:400]}"
                )
    session.connection().exec_driver_sql("SET LOCAL enable_seqscan = on")
    session.connection().exec_driver_sql("SET LOCAL enable_bitmapscan = on")
    return regressions


def _shape(statement: str) -> str:
    """A statement's select list and sources: what it reads, not how it filters."""

    return " ".join(statement.split()).split(" WHERE ")[0]


def _paired(
    baseline: list[tuple[str, Any]], layered: list[tuple[str, Any]]
) -> list[tuple[int | None, int]]:
    """``(baseline index or None, layered index)`` for every layered statement.

    Statements pair by their shape in order; a read only the layered run makes
    (a lookup its code path adds) pairs with nothing and may read no layered
    row at all.
    """

    matcher = difflib.SequenceMatcher(
        a=[_shape(sql) for sql, _ in baseline],
        b=[_shape(sql) for sql, _ in layered],
        autojunk=False,
    )
    pairs: list[tuple[int | None, int]] = []
    for tag, a_start, a_end, b_start, b_end in matcher.get_opcodes():
        if tag in {"equal", "replace"} and a_end - a_start == b_end - b_start:
            pairs.extend(zip(range(a_start, a_end), range(b_start, b_end)))
        else:
            pairs.extend((None, index) for index in range(b_start, b_end))
    return pairs
