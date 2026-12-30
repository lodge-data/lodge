"""A long date range: fetch its games and write them a batch at a time.

A range of up to ``MAX_EVENTS_PER_SYNC`` games is checked whole before anything
is written. A longer one, such as a full college season, would not fit in
memory, so its games are written ``GAME_BATCH`` at a time into the same tables.
With ``incomplete_games='fail'`` a game ESPN cannot give whole stops the sync
and the batches before it stay written; running it again upserts them by key.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import anyio

from backend.core.connectors.sources.espn.game import EspnGameError, EspnGamesUnavailable

if TYPE_CHECKING:
    from backend.core.connectors.sources.espn.seeds import Seed
    from backend.core.connectors.sources.espn.source import EspnSource, LoadedGame
    from backend.core.connectors.sources.espn.writer import EspnTableWriter

GAME_BATCH = 100
_GAME_WORKERS = 8
_NAMED_FAILURES = 20


class DateSync:
    def __init__(self, source: EspnSource, writer: EspnTableWriter, seed: Seed) -> None:
        self._source = source
        self._writer = writer
        self._seed = seed
        self._skipped: list[EspnGameError] = []
        self._loaded = 0

    def _fetch(self, event_id: str) -> LoadedGame | EspnGameError:
        try:
            return self._source.fetch_game(event_id)
        except EspnGameError as exc:
            return exc

    async def rows(self) -> AsyncIterator[dict[str, Any]]:
        """Run the sync; yield each written play row, so the stream counts them."""

        source, ids = self._source, self._seed.event_ids
        # A roster is itself many requests at once, and games share teams.
        workers = 1 if source.settings.rosters_table_name else _GAME_WORKERS
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, len(ids), GAME_BATCH):
                source.raise_if_cancelled()
                batch = ids[start : start + GAME_BATCH]
                found = await anyio.to_thread.run_sync(
                    lambda batch=batch: list(pool.map(self._fetch, batch))
                )
                failures = [item for item in found if isinstance(item, EspnGameError)]
                games = [item for item in found if not isinstance(item, EspnGameError)]
                if failures and source.settings.incomplete_games == "fail":
                    raise EspnGamesUnavailable(
                        failures,
                        written="earlier batches stay written, this batch was not. Set "
                        "incomplete_games to 'skip' to leave such games out",
                    )
                self._skipped.extend(failures)
                if games:
                    rosters = {
                        (roster.season, roster.team_id): roster
                        for game in games
                        for roster in game.rosters
                    }
                    await anyio.to_thread.run_sync(
                        lambda games=games, rosters=rosters: self._writer.write(
                            games=games, rosters=list(rosters.values())
                        )
                    )
                self._loaded += len(games)
                source.report_progress(
                    "loading_games", "Loading ESPN games", start + len(batch), len(ids), "games"
                )
                for game in games:
                    for row in game.plays:
                        yield row
        # Skipping may leave out some games, never all of them silently.
        if not self._loaded:
            raise EspnGamesUnavailable(self._skipped[:_NAMED_FAILURES])

    def details(self) -> dict[str, Any]:
        return {
            "games_listed": len(self._seed.event_ids),
            "games_loaded": self._loaded,
            "skipped": [
                {"event_id": item.event_id, "reason": item.reason} for item in self._skipped
            ],
            "not_final": self._seed.not_final,
            "tables": self._writer.tables(),
        }


__all__ = ["GAME_BATCH", "DateSync"]
