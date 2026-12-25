"""Profile the per-row materialization path for a time-series mapping with edges."""

# ruff: noqa: F403,F405

from __future__ import annotations

import cProfile
import io
import os
import pstats
import random
import time

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "PROFILE_ROWS" not in os.environ,
        reason="profiling harness: set PROFILE_ROWS (and PROFILE_RERUN/PROFILE_FILLER_COLUMNS)",
    ),
]

ROWS = int(os.environ.get("PROFILE_ROWS", "30000"))
FILLER = int(os.environ.get("PROFILE_FILLER_COLUMNS", "0"))
RERUN = os.environ.get("PROFILE_RERUN") == "1"
TEAMS = 3000


def test_profile_games_shaped_time_series_mapping(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["basketball_team", "game"],
        relationship_types=[("game_involves_team", "game", "basketball_team")],
    )
    teams = _datatable(
        db_session,
        project,
        name="teams",
        columns=[{"name": "teamid", "type": "BIGINT"}, {"name": "teamname", "type": "TEXT"}],
        pk_columns=["teamid"],
        row_count=TEAMS,
    )
    games = _datatable(
        db_session,
        project,
        name="games",
        columns=[
            {"name": "gameid", "type": "BIGINT"},
            {"name": "gamedate", "type": "TEXT"},
            {"name": "homeid", "type": "BIGINT"},
            {"name": "awayid", "type": "BIGINT"},
            {"name": "homename", "type": "TEXT"},
            {"name": "awayname", "type": "TEXT"},
            {"name": "homescore", "type": "BIGINT"},
            {"name": "awayscore", "type": "BIGINT"},
            {"name": "attendance", "type": "BIGINT"},
            {"name": "venuename", "type": "TEXT"},
            *({"name": f"stat{i}", "type": "BIGINT"} for i in range(FILLER)),
        ],
        pk_columns=["gameid"],
        row_count=ROWS,
    )
    rng = random.Random(7)
    team_rows = [{"teamid": i, "teamname": f"Team {i}"} for i in range(1, TEAMS + 1)]
    game_rows = []
    for g in range(1, ROWS + 1):
        h, a = rng.randint(1, TEAMS), rng.randint(1, TEAMS)
        game_rows.append(
            {
                "gameid": g,
                "gamedate": f"20{10 + g % 16:02d}-{1 + g % 12:02d}-{1 + g % 28:02d}",
                "homeid": h,
                "awayid": a,
                "homename": f"Team {h}",
                "awayname": f"Team {a}",
                "homescore": rng.randint(40, 100),
                "awayscore": rng.randint(40, 100),
                "attendance": rng.randint(0, 20000),
                "venuename": f"Arena {g % 500}",
                **{f"stat{i}": (g * 7 + i) % 100 for i in range(FILLER)},
            }
        )
    _patch_rows(monkeypatch, {teams.id: team_rows, games.id: game_rows})
    team_mapping = _mapping(
        db_session,
        teams,
        entity_type="basketball_team",
        identity_columns=["teamid"],
        name_column="teamname",
        property_mappings=[],
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=team_mapping,
        datatable=teams,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()
    assert run.status == "completed", run.error
    game_mapping = _mapping(
        db_session,
        games,
        entity_type="game",
        identity_columns=["gameid"],
        name_column=None,
        property_mappings=[
            {"property": c, "column": c, "type": "string"}
            for c in ("homescore", "awayscore", "venuename", *(f"stat{i}" for i in range(FILLER)))
        ],
        relationship_mappings=[
            {
                "relationship_type": "game_involves_team",
                "source_columns": [side],
                "target_entity_type": "basketball_team",
                "target_datatable_id": str(teams.id),
                "target_identity_columns": ["teamid"],
                "unresolved_target_policy": "skip",
                "valid_from_column": "gamedate",
            }
            for side in ("homeid", "awayid")
        ],
    )
    game_mapping.mapping_config = {
        **game_mapping.mapping_config,
        "aggregation": "time_series",
        "property_provenance_mode": os.environ.get("PROFILE_PROVENANCE", "property"),
        "name_template": "{homename} vs {awayname} ({gamedate})",
        "time_series_properties": [
            {
                "property": "gamedate_observation",
                "timestamp_column": "gamedate",
                "value_column": "attendance",
                "value_type": "number",
            }
        ],
    }
    db_session.add(game_mapping)
    db_session.commit()
    db_session.refresh(game_mapping)
    if RERUN:
        first = materialize_tabular_ontology_mapping(
            db_session,
            mapping=game_mapping,
            datatable=games,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        db_session.commit()
        assert first.status == "completed", first.error
        db_session.expire_all()
    profiler = cProfile.Profile()
    started = time.perf_counter()
    profiler.enable()
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=game_mapping,
        datatable=games,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    profiler.disable()
    db_session.commit()
    elapsed = time.perf_counter() - started
    assert run.status == "completed", run.error
    out = io.StringIO()
    stats = pstats.Stats(profiler, stream=out)
    stats.sort_stats("cumulative").print_stats(45)
    print(
        f"\nPROFILE rerun={RERUN} filler={FILLER} rows={ROWS} elapsed={elapsed:.1f}s "
        f"rows/s={ROWS / elapsed:.0f} entities={run.entity_count} "
        f"edges={run.relationship_count}"
    )
    print(out.getvalue()[:12000])
    out2 = io.StringIO()
    pstats.Stats(profiler, stream=out2).sort_stats("tottime").print_stats(30)
    print("TOTTIME\n" + out2.getvalue()[:8000])
