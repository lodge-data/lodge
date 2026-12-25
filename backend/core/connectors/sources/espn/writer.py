"""Commit ESPN rows to their tables and record where each row came from.

One writer serves a whole sync. A game-list sync writes once, at the end; a
season sync writes each season's teams and rosters, then its games a batch at
a time. Every write upserts by the table's key, so a batch written again (a
re-run, a worker retry) updates rows rather than duplicating them, and the
writer sums each table's batches for the sync result.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Optional

from backend.core.connectors.sources.espn.config import EspnConfig
from backend.core.connectors.sources.espn.discovery import (
    TEAM_SEASON_KEY_COLUMNS,
    DiscoveredTeam,
)
from backend.core.connectors.sources.espn.game import GAME_KEY_COLUMNS, TEAM_KEY_COLUMNS
from backend.core.connectors.sources.espn.lineage import record_lineage
from backend.core.connectors.sources.espn.plays import play_key_columns
from backend.core.connectors.sources.espn.rosters import ROSTER_KEY_COLUMNS, TeamRoster
from backend.core.connectors.sources.espn.stats import (
    PLAYER_STAT_KEY_COLUMNS,
    WIN_PROBABILITY_KEY_COLUMNS,
)
from backend.core.connectors.sources.tabular_sync import (
    TabularCommitSummary,
    commit_tabular_table,
)

if TYPE_CHECKING:
    from sqlmodel import Session

CONNECTOR_TYPE = "espn"


def plays_source_path(settings: EspnConfig) -> str:
    # One sport per plays table: its columns and key are the sport's.
    return f"{CONNECTOR_TYPE}:plays:{settings.league.sport}"


class EspnTableWriter:
    def __init__(
        self,
        settings: EspnConfig,
        *,
        session_factory: Callable[[], Session],
        connector: Any,
        job_id: Optional[str],
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._connector = connector
        self._job_id = job_id
        self._summaries: dict[str, TabularCommitSummary] = {}
        league = settings.league.path
        #: Each stream's (table name, or None when not requested; source path; key).
        self._targets: dict[str, tuple[Optional[str], str, tuple[str, ...]]] = {
            "plays": (settings.plays_table_name if settings.include_plays else None,
                      plays_source_path(settings), play_key_columns(settings.league)),
            "games": (settings.games_table_name, f"{CONNECTOR_TYPE}:games", GAME_KEY_COLUMNS),
            "teams": (settings.teams_table_name, f"{CONNECTOR_TYPE}:teams:{league}",
                      TEAM_KEY_COLUMNS),
            "team_seasons": (settings.team_seasons_table_name,
                             f"{CONNECTOR_TYPE}:team_seasons:{league}", TEAM_SEASON_KEY_COLUMNS),
            "player_stats": (settings.player_stats_table_name,
                             f"{CONNECTOR_TYPE}:player_stats", PLAYER_STAT_KEY_COLUMNS),
            "win_probability": (settings.win_probability_table_name,
                                f"{CONNECTOR_TYPE}:win_probability",
                                WIN_PROBABILITY_KEY_COLUMNS),
            "rosters": (settings.rosters_table_name, f"{CONNECTOR_TYPE}:rosters:{league}",
                        ROSTER_KEY_COLUMNS),
        }

    def write(
        self,
        *,
        games: Sequence[Any] = (),
        rosters: Sequence[TeamRoster] = (),
        teams: Sequence[DiscoveredTeam] = (),
    ) -> None:
        """Commit every requested table's rows from these games, rosters and teams."""

        team_rows = {(row["league"], row["espn_team_id"]): row
                     for game in games for row in game.teams}
        team_rows.update({(team.team["league"], team.team_id): team.team for team in teams})
        rows_by_stream: dict[str, list[dict[str, Any]]] = {
            "plays": [row for game in games for row in game.plays],
            "games": [game.row for game in games],
            "teams": list(team_rows.values()),
            "team_seasons": [team.team_season for team in teams],
            "player_stats": [row for game in games for row in game.player_stats],
            "win_probability": [row for game in games for row in game.win_probability],
            "rosters": [row for roster in rosters for row in roster.rows],
        }
        written: dict[str, uuid.UUID] = {}
        for stream, rows in rows_by_stream.items():
            name, path, key = self._targets[stream]
            if name is None or not rows:
                continue
            # The job id scopes the commit: a worker retry of the same batch is a
            # no-op, while a later sync's re-fetch lands as its own upsert.
            summary = commit_tabular_table(
                session_factory=self._session_factory, connector=self._connector, rows=rows,
                display_name=name, source_path=path, key_columns=list(key),
                idempotency_scope=self._job_id,
            )
            self._summaries.setdefault(stream, TabularCommitSummary(display_name=name)).add(
                summary, reason="batch"
            )
            written[stream] = uuid.UUID(summary["id"])
        if written:
            record_lineage(
                self._session_factory, self._connector, connector_type=CONNECTOR_TYPE,
                tables=written, games=list(games), rosters=list(rosters), teams=list(teams),
            )

    def tables(self) -> list[dict[str, Any]]:
        """Each written table: id, display name, rows written and batches."""

        return [summary for item in self._summaries.values() if (summary := item.as_dict())]


__all__ = ["CONNECTOR_TYPE", "EspnTableWriter", "plays_source_path"]
