"""Opt-in scale check: linking by identifier reads claims per write window, not per row.

Ten thousand roster rows (``LODGE_IDENTIFIER_LINK_ROWS``) name 500 teams by
analytics id. The run must link every row whose id a team holds and read the
claims table a fixed number of times per window. The elapsed time is printed.
Reruns, whose existing links are preloaded window by window, are covered at
small scale in ``test_tabular_identifier_relationship_targets``: the synchronous
runner used here refuses any rerun with more than one page of stale
contributions, for target-mapping links as well.
Run with ``LODGE_RUN_IDENTIFIER_LINK_BENCHMARK=1``.
"""

from __future__ import annotations

import os
import time

import pytest
from sqlalchemy import event, func
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    DEFAULT_ROW_WRITE_BATCH_SIZE,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_tabular_identifier_relationship_targets import (
    add_namespace,
    approve,
    roster_config,
    run,
    team_config,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_IDENTIFIER_LINK_BENCHMARK") != "1",
        reason="set LODGE_RUN_IDENTIFIER_LINK_BENCHMARK=1",
    ),
]

TEAMS = 500
ROSTER_ROWS = int(os.environ.get("LODGE_IDENTIFIER_LINK_ROWS", "10000"))
MISSING_EVERY = 50


def _played_for_count(session: Session) -> int:
    session.expire_all()
    return session.scalar(
        select(func.count())
        .select_from(EntityRelationship)
        .where(col(EntityRelationship.relationship_type) == "played_for")
    )


def test_ten_thousand_rows_link_by_identifier_with_a_fixed_number_of_claim_reads(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "player"],
        relationship_types=[("played_for", "player", "team")],
        cardinalities={"played_for": "many_to_many"},
    )
    add_namespace(db_session, project)
    teams = _datatable(
        db_session,
        project,
        name="All teams",
        columns=_columns("team_key", "team_name", "hoops_id"),
        pk_columns=["team_key"],
        row_count=TEAMS,
    )
    rosters = _datatable(
        db_session,
        project,
        name="Rosters",
        columns=_columns("player_id", "player_name", "teamid"),
        pk_columns=["player_id"],
        row_count=ROSTER_ROWS,
    )
    roster_rows = [
        {
            "player_id": f"p{index}",
            "player_name": f"Player {index}",
            # Every 50th row names an id no team holds.
            "teamid": f"x{index}" if index % MISSING_EVERY == 0 else str(index % TEAMS),
        }
        for index in range(ROSTER_ROWS)
    ]
    _patch_rows(
        monkeypatch,
        {
            teams.id: [
                {"team_key": f"t{index}", "team_name": f"Team {index}", "hoops_id": str(index)}
                for index in range(TEAMS)
            ],
            rosters.id: roster_rows,
        },
    )
    team_mapping = approve(db_session, project, teams, team_config(teams))
    assert run(db_session, project, team_mapping, teams).status == "completed"
    mapping = approve(db_session, project, rosters, roster_config(rosters))

    claim_reads: list[str] = []

    def count_claim_reads(_conn, _cursor, statement, _params, _context, _many) -> None:
        if statement.lstrip().upper().startswith("SELECT") and (
            "entity_identifier_claims" in statement
        ):
            claim_reads.append(statement)

    event.listen(Engine, "before_cursor_execute", count_claim_reads)
    try:
        started = time.perf_counter()
        result = run(db_session, project, mapping, rosters)
        elapsed = time.perf_counter() - started
    finally:
        event.remove(Engine, "before_cursor_execute", count_claim_reads)

    missing = ROSTER_ROWS // MISSING_EVERY
    assert result.status == "completed", result.failures
    assert _played_for_count(db_session) == ROSTER_ROWS - missing
    assert result.unresolved_target_count == missing
    # Three set-based claim reads per write window, never one per row.
    windows = -(-ROSTER_ROWS // DEFAULT_ROW_WRITE_BATCH_SIZE)
    assert len(claim_reads) <= 3 * windows, [s[:200] for s in claim_reads]
    print(f"\n{ROSTER_ROWS} rows by identifier: {elapsed:.2f}s, {len(claim_reads)} claim reads")
