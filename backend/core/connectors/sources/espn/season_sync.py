"""A season sync: discover each season, write its teams and rosters, then its games.

Seasons are read one at a time, in ascending order. For each, discovery
(:mod:`.discovery`) lists every team, roster and scheduled game; the teams
and rosters are written at once, then the games are fetched and written
``GAME_BATCH`` at a time, so a full college season never sits in memory.

Games on a schedule that are not final (not yet played, postponed,
canceled) are counted per season, not loaded; the next sync of the season
loads those that have since finished. A game ESPN cannot fully provide, or a
roster it lists but cannot give whole, follows ``incomplete_games``: 'skip'
lists it in the sync result, 'fail' stops the sync. Because rows are written
batch by batch, a failing sync keeps the batches written before it; re-running
upserts them by key without duplicating a row.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import anyio

from backend.core.connectors.sources.espn import client
from backend.core.connectors.sources.espn.config import CURRENT_SEASON
from backend.core.connectors.sources.espn.discovery import SeasonDiscovery, discover_season
from backend.core.connectors.sources.espn.game import (
    EspnGameError,
    EspnGamesUnavailable,
    not_final_status,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.espn.source import EspnSource, LoadedGame
    from backend.core.connectors.sources.espn.writer import EspnTableWriter

#: Games fetched, checked and written together.
GAME_BATCH = 100
_GAME_WORKERS = 8


class EspnRostersUnavailable(RuntimeError):
    """Rosters ESPN lists for a season but cannot give whole, under ``incomplete_games='fail'``."""

    def __init__(self, failures: list[dict[str, str]]) -> None:
        detail = "; ".join(failure["reason"] for failure in failures)
        super().__init__(f"{len(failures)} roster(s) could not be loaded: {detail}")
        self.failures = failures


@dataclass
class _Batch:
    """One batch of fetched games, sorted by outcome."""

    games: list[LoadedGame] = field(default_factory=list)
    failures: list[EspnGameError] = field(default_factory=list)
    not_final: int = 0


def _fetch(source: EspnSource, event_id: str) -> LoadedGame | EspnGameError | None:
    """The loaded game, the reason ESPN cannot give it whole, or ``None`` when not final."""

    try:
        url, payload = client.fetch_summary(event_id, source.settings.league)
        if not_final_status(event_id, payload) is not None:
            return None
        return source.load_game(event_id, url, payload, discovered=True)
    except EspnGameError as exc:
        return exc


class SeasonSync:
    def __init__(self, source: EspnSource, writer: EspnTableWriter) -> None:
        self._source = source
        self._writer = writer
        self.seasons: list[dict[str, Any]] = []
        self.skipped_games: list[dict[str, str]] = []
        self.skipped_rosters: list[dict[str, str]] = []

    def _season_years(self) -> list[int]:
        league = self._source.settings.league
        return sorted({client.fetch_current_season(league) if season == CURRENT_SEASON
                       else int(season) for season in self._source.settings.seasons})

    def _discover(self, season: int) -> SeasonDiscovery:
        settings, source = self._source.settings, self._source
        return discover_season(
            settings.league, season,
            rosters=settings.rosters_table_name is not None,
            events=settings.load_games,
            raise_if_cancelled=source.raise_if_cancelled,
            report=lambda done, total: source.report_progress(
                "discovering_teams", f"Reading ESPN's {season} teams", done, total, "teams"
            ),
        )

    def _fetch_batch(self, pool: ThreadPoolExecutor, event_ids: list[str]) -> _Batch:
        batch = _Batch()
        for result in pool.map(lambda event_id: _fetch(self._source, event_id), event_ids):
            if result is None:
                batch.not_final += 1
            elif isinstance(result, EspnGameError):
                batch.failures.append(result)
            else:
                batch.games.append(result)
        return batch

    def _accept_rosters(self, found: SeasonDiscovery) -> None:
        if not found.roster_failures:
            return
        if self._source.settings.incomplete_games == "fail":
            raise EspnRostersUnavailable(found.roster_failures)
        self.skipped_rosters.extend(found.roster_failures)

    async def rows(self) -> AsyncIterator[dict[str, Any]]:
        """Run the sync; yield each written play row, so the stream counts them."""

        source = self._source
        with ThreadPoolExecutor(max_workers=_GAME_WORKERS) as pool:
            for season in await anyio.to_thread.run_sync(self._season_years):
                source.raise_if_cancelled()
                found = await anyio.to_thread.run_sync(self._discover, season)
                self._accept_rosters(found)
                await anyio.to_thread.run_sync(
                    lambda: self._writer.write(rosters=found.rosters, teams=found.teams)
                )
                summary: dict[str, Any] = {
                    "season": season,
                    "teams": len(found.teams),
                    "rosters": len(found.rosters),
                    "athletes": sum(len(roster.rows) for roster in found.rosters),
                    "teams_without_roster": found.without_roster,
                    "games_listed": len(found.event_ids),
                    "games_loaded": 0,
                    "games_not_final": 0,
                    "games_skipped": 0,
                }
                self.seasons.append(summary)
                # Discovery lists no games when they are not loaded.
                for start in range(0, len(found.event_ids), GAME_BATCH):
                    source.raise_if_cancelled()
                    ids = found.event_ids[start:start + GAME_BATCH]
                    async for row in self._games(pool, ids, summary):
                        yield row
                    source.report_progress("loading_games", f"Loading ESPN's {season} games",
                                           start + len(ids), len(found.event_ids), "games")

    async def _games(
        self, pool: ThreadPoolExecutor, event_ids: list[str], summary: dict[str, Any]
    ) -> AsyncIterator[dict[str, Any]]:
        batch = await anyio.to_thread.run_sync(self._fetch_batch, pool, event_ids)
        if batch.failures and self._source.settings.incomplete_games == "fail":
            raise EspnGamesUnavailable(
                batch.failures, written="earlier batches stay written, this batch was not"
            )
        self.skipped_games.extend(
            {"event_id": exc.event_id, "reason": exc.reason} for exc in batch.failures
        )
        if batch.games:
            await anyio.to_thread.run_sync(lambda: self._writer.write(games=batch.games))
        summary["games_loaded"] += len(batch.games)
        summary["games_skipped"] += len(batch.failures)
        summary["games_not_final"] += batch.not_final
        for game in batch.games:
            for row in game.plays:
                yield row

    def details(self) -> dict[str, Any]:
        return {"seasons": self.seasons, "skipped": self.skipped_games,
                "skipped_rosters": self.skipped_rosters, "tables": self._writer.tables()}


__all__ = ["GAME_BATCH", "EspnRostersUnavailable", "SeasonSync"]
