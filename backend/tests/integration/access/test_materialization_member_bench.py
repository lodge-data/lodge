"""Opt-in bench: a Main rebuild with a large merged member vs without one.

A merge joins a branch to Main by membership; its rows keep the branch label
until compaction relabels them, which on a large project takes weeks. Main's
materialization must not slow down in that window. This bench materializes a
players-shaped mapping (identifier claims, a relationship to a reference
type, numeric properties) into Main, then rebuilds it three times with one
changed property per row:

- ``none``: every Main row is unlabelled.
- ``member``: every Main row of the project is relabelled to a merged
  member branch first, the state a merge leaves behind before compaction.
- ``none_again``: labels restored; with ``none`` it brackets ``member``,
  and their mean is the baseline the member rebuild is held to.

It prints each rebuild's wall time, its named stage timings, how much of the
row loop its named parts attribute, and the statements that account for the most
database time. Run with:

    LODGE_RUN_MATERIALIZATION_MEMBER_BENCH=1 LODGE_BENCH_ROWS=50000 \
    pytest backend/tests/integration/access/test_materialization_member_bench.py -s
"""

from __future__ import annotations

import os
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as tabular_service
from backend.core.db.owner_operations import maintenance_connection
from backend.core.project_branches.contract_tables import LAYERED_TABLES
from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_MATERIALIZATION_MEMBER_BENCH") != "1",
        reason="set LODGE_RUN_MATERIALIZATION_MEMBER_BENCH=1 to run the member bench",
    ),
]

_ROW_COUNT = int(os.environ.get("LODGE_BENCH_ROWS", "20000"))
_PROPERTIES = int(os.environ.get("LODGE_BENCH_PROPS", "12"))
_TEAMS = 400
_TOP_STATEMENTS = int(os.environ.get("LODGE_BENCH_TOP_STATEMENTS", "15"))
_ALLOWED_SLOWDOWN = float(os.environ.get("LODGE_BENCH_ALLOWED_SLOWDOWN", "0.10"))
# Log the plan (ANALYZE, BUFFERS) of every statement slower than this many
# milliseconds to the server log through auto_explain; needs a superuser.
_AUTO_EXPLAIN_MS = os.environ.get("LODGE_BENCH_AUTO_EXPLAIN_MS")


class _StatementClock:
    """Database time per statement shape, across every connection of every engine."""

    _NUMBERS = re.compile(r"\d+")

    def __init__(self) -> None:
        self.seconds: dict[str, float] = defaultdict(float)
        self.calls: dict[str, int] = defaultdict(int)
        self.examples: dict[str, str] = {}

    def _before(self, conn, cursor, statement, parameters, context, executemany) -> None:
        if _AUTO_EXPLAIN_MS and not conn.info.get("member_bench_explains"):
            conn.info["member_bench_explains"] = True
            cursor.execute(
                "LOAD 'auto_explain'; "
                f"SET auto_explain.log_min_duration = {int(_AUTO_EXPLAIN_MS)}; "
                "SET auto_explain.log_analyze = on; SET auto_explain.log_buffers = on"
            )
        conn.info.setdefault("member_bench_started", []).append(time.perf_counter())

    def _after(self, conn, cursor, statement, parameters, context, executemany) -> None:
        started = conn.info["member_bench_started"].pop()
        flat = " ".join(statement.split())
        key = self._NUMBERS.sub("N", flat[:220])
        self.seconds[key] += time.perf_counter() - started
        self.calls[key] += 1
        self.examples.setdefault(key, flat)

    @contextmanager
    def running(self) -> Iterator[_StatementClock]:
        event.listen(Engine, "before_cursor_execute", self._before)
        event.listen(Engine, "after_cursor_execute", self._after)
        try:
            yield self
        finally:
            event.remove(Engine, "before_cursor_execute", self._before)
            event.remove(Engine, "after_cursor_execute", self._after)

    def top(self, count: int) -> list[tuple[str, float, int]]:
        ranked = sorted(self.seconds.items(), key=lambda item: -item[1])[:count]
        return [(key, seconds, self.calls[key]) for key, seconds in ranked]


def _layered_tables_with_project(session: Session) -> list[str]:
    rows = session.execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'project_id' "
            "AND table_name = ANY(:tables)"
        ),
        {"tables": sorted(LAYERED_TABLES)},
    ).scalars()
    return sorted(rows)


def _relabel(session: Session, project_id: uuid.UUID, old: str, new: str) -> dict[str, int]:
    """Move the project's Main rows between labels, as a merge flip and compaction would."""

    moved: dict[str, int] = {}
    session.execute(text("SET LOCAL session_replication_role = replica"))
    for table in _layered_tables_with_project(session):
        moved[table] = session.execute(
            text(
                f"UPDATE {table} SET project_branch_id = {new} "
                f"WHERE project_id = :project AND {old}"
            ),
            {"project": project_id},
        ).rowcount
    session.commit()
    return moved


def _settle() -> None:
    """Compact and analyze the graph tables so every rebuild starts from the same layout.

    A relabel rewrites every row; without this the later rebuilds would also
    measure the dead rows the earlier relabels and rebuilds left behind.
    """

    # VACUUM FULL needs the table owner; as the runtime role it is skipped.
    with maintenance_connection() as connection:
        for table in sorted(LAYERED_TABLES):
            connection.execute(text(f"VACUUM (FULL, ANALYZE) {table}"))


def _join_main_as_member(session: Session, project: Project, user_id: uuid.UUID) -> uuid.UUID:
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Merged season",
        status="merged",
        merged_at=utcnow(),
        created_by=user_id,
    )
    session.add(branch)
    session.commit()
    # The merge run and commit rows a real merge records are not what this
    # bench measures; their foreign keys are skipped, not the membership.
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(
        text(
            "INSERT INTO project_main_members (branch_id, project_id, tenant_id, merge_run_id, "
            "commit_id, state, joined_at, created_at, updated_at) VALUES (:branch, :project, "
            ":tenant, gen_random_uuid(), gen_random_uuid(), 'member', now(), now(), now())"
        ),
        {"branch": branch.id, "project": project.id, "tenant": project.tenant_id},
    )
    session.commit()
    return branch.id


def _leave_main(session: Session, branch_id: uuid.UUID) -> None:
    session.execute(
        text("UPDATE project_main_members SET state = 'compacted' WHERE branch_id = :branch"),
        {"branch": branch_id},
    )
    session.commit()


def _player_rows(count: int, generation: int) -> list[dict[str, str]]:
    rows = []
    for index in range(count):
        row = {
            "playerid": f"P{index:08d}",
            "player_name": f"Player {index:08d}",
            "teamid_0": f"TE{(index * 7) % _TEAMS:05d}",
            "teamid_1": f"TE{(index * 11 + 3) % _TEAMS:05d}",
        }
        for p in range(_PROPERTIES):
            row[f"stat_{p:02d}"] = str((index * 31 + p * 7) % 100_000)
        # One changed property per row per rebuild, like a nightly refresh.
        row["stat_00"] = str(index * 13 + generation)
        rows.append(row)
    return rows


def test_main_rebuild_with_a_large_merged_member(
    engine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _create_user

    session = Session(engine)
    request.addfinalizer(session.close)
    user = _create_user(
        session, email=f"member-bench-{uuid.uuid4().hex[:8]}@test.local", is_admin=True
    )
    project = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Member Bench Project",
        description="Main rebuild with a merged member",
        owner_id=user.id,
    )
    session.add(project)
    session.commit()

    tables: dict[uuid.UUID, list[dict[str, str]]] = {}
    monkeypatch.setattr(
        tabular_service,
        "open_row_stream",
        fake_open_row_stream_by_table(tables, batch_size=5000),
    )

    def fenced_side_write(operation) -> None:
        with Session(engine) as side_session:
            operation(side_session)
            side_session.commit()

    def materialize(
        mapping: TabularOntologyMapping, table: DataTable, *, rebuild: bool = False
    ) -> dict[str, Any]:
        queued = enqueue_materialization_run(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            force_rebuild=rebuild,
        )
        session.commit()
        with Session(engine) as claim_session:
            claim = claim_materialization_run(claim_session, run_id=queued.id)
            claim_session.commit()
        assert isinstance(claim, Claimed), claim
        session.expire_all()
        run = session.get(type(queued), queued.id)
        terminal = MaterializationTerminalState()
        started = time.perf_counter()
        run = tabular_service.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            include_inferred_relationships=False,
            existing_run=run,
            deferred_terminal_state=terminal,
            phase_checkpoint=session.commit,
            fenced_side_write=fenced_side_write,
        )
        elapsed = time.perf_counter() - started
        status, error = terminal.require()
        assert error is None, f"terminal error: {error}"
        assert status == "completed"
        run.status = "completed"
        run.completed_at = utcnow()
        session.add(run)
        session.commit()
        return {"elapsed": elapsed, "run": run}

    def add_table(name: str, columns: list[str], rows: list[dict[str, str]]) -> DataTable:
        table = DataTable(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name=name,
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            columns=[{"name": column, "type": "TEXT"} for column in columns],
            row_count=len(rows),
        )
        tables[table.id] = rows
        session.add(table)
        return table

    def add_type(name: str) -> None:
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name,
                properties=[],
            )
        )

    team_rows = [{"teamid": f"TE{index:05d}", "name": f"Team {index}"} for index in range(_TEAMS)]
    team_table = add_table("bench_teams", ["teamid", "name"], team_rows)
    add_type("team")
    team_mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=team_table.id,
        version=1,
        status="active",
        name="bench_teams -> team",
        schema_fingerprint=schema_fingerprint(team_table),
        mapping_config={
            "entity_type": "team",
            "identity_columns": ["teamid"],
            "name_column": "name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(team_table),
        },
    )
    session.add(team_mapping)
    session.commit()
    materialize(team_mapping, team_table)

    add_type("player")
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="player_on_team",
            display_name="player on team",
            from_entity_type="player",
            to_entity_type="team",
            cardinality="many_to_many",
            properties=[],
        )
    )
    if (
        session.exec(
            select(IdentityNamespace).where(
                IdentityNamespace.tenant_id == project.tenant_id,
                IdentityNamespace.name == "playerid",
            )
        ).first()
        is None
    ):
        session.add(
            IdentityNamespace(
                tenant_id=project.tenant_id,
                name="playerid",
                display_name="Player ID",
                value_kind="string",
                active=True,
            )
        )
    player_columns = [
        "playerid",
        "player_name",
        "teamid_0",
        "teamid_1",
        *[f"stat_{p:02d}" for p in range(_PROPERTIES)],
    ]
    player_table = add_table("bench_players", player_columns, _player_rows(_ROW_COUNT, 0))
    player_mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=player_table.id,
        version=1,
        status="active",
        name="bench_players -> player",
        schema_fingerprint=schema_fingerprint(player_table),
        mapping_config={
            "entity_type": "player",
            "identity_columns": ["playerid"],
            "name_column": "player_name",
            "property_provenance_mode": "row",
            "profile_consolidation_mode": "deferred",
            "identity_resolution": {
                "enabled": True,
                "identifier_claims": [
                    {"namespace": "playerid", "column": "playerid", "role": "entity_unique"}
                ],
            },
            "property_mappings": [
                {"property": f"stat_{p:02d}", "column": f"stat_{p:02d}", "type": "number"}
                for p in range(_PROPERTIES)
            ],
            "relationship_mappings": [
                {
                    "source_columns": [column],
                    "relationship_type": "player_on_team",
                    "target_mapping_id": str(team_mapping.id),
                    "target_entity_type": "team",
                    "target_datatable_id": str(team_table.id),
                    "target_identity_columns": ["teamid"],
                    "unresolved_target_policy": "skip",
                }
                for column in ("teamid_0", "teamid_1")
            ],
            "schema_fingerprint": schema_fingerprint(player_table),
        },
    )
    session.add(player_mapping)
    session.commit()
    build = materialize(player_mapping, player_table)
    assert build["run"].entity_count == _ROW_COUNT

    member_id: uuid.UUID | None = None
    results: dict[str, dict[str, Any]] = {}
    for generation, scenario in enumerate(("none", "member", "none_again"), start=1):
        if scenario == "member":
            member_id = _join_main_as_member(session, project, user.id)
            moved = _relabel(session, project.id, "project_branch_id IS NULL", f"'{member_id}'")
            print({"relabelled_to_member": {k: v for k, v in moved.items() if v}})
        elif scenario == "none_again":
            assert member_id is not None
            _relabel(session, project.id, f"project_branch_id = '{member_id}'", "NULL")
            _leave_main(session, member_id)
        _settle()
        tables[player_table.id] = _player_rows(_ROW_COUNT, generation)
        session.execute(text(f"DO $$BEGIN RAISE LOG 'member bench rebuild: {scenario}'; END$$"))
        session.commit()
        clock = _StatementClock()
        with clock.running():
            outcome = materialize(player_mapping, player_table, rebuild=True)
        assert outcome["run"].entity_count == _ROW_COUNT
        results[scenario] = {"elapsed": outcome["elapsed"], "clock": clock, "run": outcome["run"]}
        _print_rebuild(scenario, outcome, clock)
        claims = _claim_counts(session, project.id)
        print({"identifier_claims": claims})
        # A rebuild of unchanged identities reuses every claim: none is
        # inserted again and every one stays active, whichever label it has.
        assert claims == {"total": _ROW_COUNT, "active": _ROW_COUNT}, claims

    # The two unlabelled rebuilds bracket the member rebuild; their mean is
    # the baseline, so drift across the three runs cancels instead of
    # counting for or against the member.
    baseline = (results["none"]["elapsed"] + results["none_again"]["elapsed"]) / 2
    slowdown = results["member"]["elapsed"] / baseline - 1
    print(
        {
            "rows": _ROW_COUNT,
            "none_seconds": round(results["none"]["elapsed"], 2),
            "member_seconds": round(results["member"]["elapsed"], 2),
            "none_again_seconds": round(results["none_again"]["elapsed"], 2),
            "member_slowdown": f"{slowdown:+.1%}",
        }
    )
    assert slowdown <= _ALLOWED_SLOWDOWN, f"member rebuild {slowdown:+.1%} slower than none"


def _claim_counts(session: Session, project_id: uuid.UUID) -> dict[str, int]:
    total, active = session.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE revoked_at IS NULL) "
            "FROM entity_identifier_claims WHERE project_id = :project"
        ),
        {"project": project_id},
    ).one()
    return {"total": int(total), "active": int(active)}


def _print_rebuild(scenario: str, outcome: dict[str, Any], clock: _StatementClock) -> None:
    run = outcome["run"]
    payload = (run.execution_options or {}).get("stage_timings", {})
    seconds = payload.get("seconds", {}) if isinstance(payload, dict) else {}
    loop = float(seconds.get("materialize_rows", 0.0))
    loop_parts = sum(
        float(value) for name, value in seconds.items() if name.startswith("materialize_rows.")
    )
    print(
        f"\n=== {scenario}: {outcome['elapsed']:.2f}s wall; row loop {loop:.2f}s, "
        f"its named parts {loop_parts:.2f}s"
    )
    for name, value in sorted(seconds.items(), key=lambda item: -float(item[1]))[:30]:
        print(f"  stage {name}: {float(value):.2f}s")
    for key, db_seconds, calls in clock.top(_TOP_STATEMENTS):
        print(f"  sql {db_seconds:8.2f}s {calls:6d}x  {key}")
