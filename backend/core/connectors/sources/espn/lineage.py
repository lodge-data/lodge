"""Record where every emitted ESPN table row came from."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

from backend.core.connectors.lineage.emission import emit_connector_output_lineage
from backend.modules.assets import AssetKind

if TYPE_CHECKING:
    from sqlmodel import Session

#: The column of each per-game table that names the game.
GAME_IDENTITY_COLUMN = {
    "plays": "game_id",
    "games": "espn_event_id",
    "player_stats": "game_id",
    "win_probability": "game_id",
}


def _edges(
    stream: str, games: list[Any], rosters: list[Any], teams: list[Any]
) -> Iterator[tuple[str, str, dict]]:
    """``(source_url, record_id, row identity)`` for each edge into ``stream``'s table.

    A per-game table's rows trace to the game they name, a team to each game
    that named it or to the season team record it was discovered at, a team
    season to that record, and a roster to the ESPN roster URL it was listed at.
    """

    if stream == "team_seasons":
        for team in teams:
            yield team.url, f"{team.season}:{team.team_id}", {
                "league": team.team["league"], "season": team.season,
                "espn_team_id": team.team_id,
            }
        return
    if stream == "teams":
        for team in teams:
            yield team.url, f"{team.season}:{team.team_id}", {
                "league": team.team["league"], "espn_team_id": team.team_id,
            }
    if stream == "rosters":
        for roster in rosters:
            yield roster.url, f"{roster.season}:{roster.team_id}", {
                "league": roster.league, "season": roster.season,
                "espn_team_id": roster.team_id,
            }
        return
    for game in games:
        if stream == "teams":
            for team in game.teams:
                yield game.url, game.event_id, {
                    "league": team["league"], "espn_team_id": team["espn_team_id"],
                }
        else:
            yield game.url, game.event_id, {GAME_IDENTITY_COLUMN[stream]: game.event_id}


def record_lineage(
    session_factory: Callable[[], Session],
    connector: Any,
    *,
    connector_type: str,
    tables: dict[str, uuid.UUID],
    games: list[Any],
    rosters: list[Any],
    teams: list[Any],
) -> None:
    """One edge per source record per table; ``tables`` maps each written stream to its table."""

    with session_factory() as session:
        for stream, table_id in tables.items():
            for source_url, record_id, identity in _edges(stream, games, rosters, teams):
                emit_connector_output_lineage(
                    session,
                    connector_config_id=connector.id,
                    project_id=connector.project_id,
                    downstream_kind=AssetKind.DATATABLE,
                    downstream_id=table_id,
                    source_path=f"{connector_type}:{stream}",
                    source_url=source_url,
                    locator={"stream": stream, "record_id": record_id},
                    downstream_locator={"identity": identity},
                )
        session.commit()
