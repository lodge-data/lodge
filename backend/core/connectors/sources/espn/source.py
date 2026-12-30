"""ESPN connector: teams, rosters, games, play-by-play, box scores and win probability.

One ESPN league per connector (``league``, a ``sport/league`` path such as
``basketball/mens-college-basketball`` or ``football/nfl``). One stream,
``plays``, carries the sync; a sync writes:

* a plays table (unless ``include_plays`` is off), one row per play, keyed by
  ``(game_id, sequence)`` or, in baseball, ``(game_id, play_id)``;
* a games table, one row per game keyed by ``espn_event_id``;
* when named, a teams table keyed by ``(league, espn_team_id)``, a team
  seasons table keyed by ``(league, season, espn_team_id)``, a player stats
  table keyed by ``(game_id, athlete_id, stat_group, stat)``, a win
  probability table keyed by ``(game_id, play_id)``, and a rosters table of
  athletes per team and season (:mod:`.rosters`).

Games come from :mod:`.config`'s seed modes. In the three game modes (list,
datatable, dates) every game is fetched and checked before any row is
committed, except a date range too long for that (:mod:`.date_sync`). With
``incomplete_games='fail'`` (the default) a game that is unknown, not final, or
missing a requested table fails the sync naming each such event, and every
table is left as it was. With ``'skip'`` those games are
left out and listed, each with its reason, in the sync result. The season mode
discovers every team, roster and game of each season and writes them in
batches (:mod:`.season_sync`). Re-running a sync upserts by key, so a game
fetched again lands as a new table transaction without duplicating rows. Each
row gets a lineage edge to the ESPN URL it was read from.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Optional

import anyio
import httpx
from lodge_egress import EgressError

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    truncate_error_message,
)
from backend.core.connectors.sources.espn.client import (
    EspnApiError,
    EspnDiscoveryError,
    EspnResponseError,
    check_reachable,
    fetch_summary,
)
from backend.core.connectors.sources.espn.config import (
    MAX_EVENTS_PER_SYNC,
    EspnConfigError,
    parse_config,
    table_names,
)
from backend.core.connectors.sources.espn.date_sync import DateSync
from backend.core.connectors.sources.espn.game import (
    EspnGameError,
    EspnGamesUnavailable,
    game_row,
    team_rows,
)
from backend.core.connectors.sources.espn.plays import play_key_columns, plays_rows
from backend.core.connectors.sources.espn.rosters import RosterCache, TeamRoster
from backend.core.connectors.sources.espn.season_sync import EspnRostersUnavailable, SeasonSync
from backend.core.connectors.sources.espn.seeds import Seed, scoreboard_seed, table_event_ids
from backend.core.connectors.sources.espn.spec import espn_spec
from backend.core.connectors.sources.espn.stats import player_stat_rows, win_probability_rows
from backend.core.connectors.sources.espn.writer import (
    CONNECTOR_TYPE,
    EspnTableWriter,
    plays_source_path,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

PLAYS_STREAM = "plays"


@dataclass(frozen=True)
class LoadedGame:
    """A game the sync fetched and checked, with its rows for every requested table."""

    event_id: str
    url: str
    row: dict[str, Any]
    plays: list[dict[str, Any]] = field(default_factory=list)
    teams: list[dict[str, Any]] = field(default_factory=list)
    player_stats: list[dict[str, Any]] = field(default_factory=list)
    win_probability: list[dict[str, Any]] = field(default_factory=list)
    rosters: list[TeamRoster] = field(default_factory=list)


class EspnPlaysStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"
    name: ClassVar[str] = PLAYS_STREAM
    primary_key: ClassVar[list[str]] = ["game_id", "sequence"]
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: EspnSource) -> None:
        self._source = source
        settings = source.settings
        if settings.include_plays:
            # Each stream instance can use a different league's row key.
            self.primary_key = list(play_key_columns(settings.league))  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        source = self._source
        if source.settings.seed_mode == "season":
            async for row in source.season_sync().rows():
                yield StreamRecord(data=row, file_info=None)
            return
        seed = await source.resolve_seed()
        if not seed.event_ids:
            source.accept_games([], [], seed.not_final)
            return
        if len(seed.event_ids) > MAX_EVENTS_PER_SYNC:
            async for row in source.date_sync(seed).rows():
                yield StreamRecord(data=row, file_info=None)
            return
        games: list[LoadedGame] = []
        failures: list[EspnGameError] = []
        for index, event_id in enumerate(seed.event_ids, start=1):
            source.raise_if_cancelled()
            try:
                games.append(await anyio.to_thread.run_sync(source.fetch_game, event_id))
            except EspnGameError as exc:
                failures.append(exc)
            source.report_progress("fetching_games", "Fetching ESPN games", index,
                                   len(seed.event_ids), "games")
        # Skipping may leave out some games, never all of them silently.
        if failures and (source.settings.incomplete_games == "fail" or not games):
            raise EspnGamesUnavailable(failures)
        source.accept_games(games, failures, seed.not_final)
        for game in games:
            for row in game.plays:
                yield StreamRecord(data=row, file_info=None)


@SourceRegistry.register
class EspnSource(Source):
    connector_type: ClassVar[str] = CONNECTOR_TYPE
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "league",
        "seed_mode",
        "seed_items",
        "seed_datatable_id",
        "seed_column",
        "start_date",
        "end_date",
        "seasons",
    ]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        return table_names(config)

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self.settings = parse_config(config)
        self._session_factory: Optional[Callable[[], Session]] = None
        self._connector: Any = None
        self._job_id: Optional[str] = None
        self._cancel_checker: Optional[Callable[[], bool]] = None
        self._progress_reporter: Optional[Callable[[dict[str, Any]], None]] = None
        # Every game the sync accepted, in seed order, and what it left out.
        self._games: list[LoadedGame] = []
        self._skipped: list[dict[str, str]] = []
        self._not_final: list[dict[str, str]] = []
        self._rosters = RosterCache(self.settings.league)
        #: A sync that writes as it reads, and so has its own account of itself.
        self._batched: Optional[SeasonSync | DateSync] = None

    def __repr__(self) -> str:
        return (f"<EspnSource league={self.settings.league.path!r} "
                f"seed_mode={self.settings.seed_mode!r}>")

    def bind_runtime(self, *, session_factory: Callable[[], Session], connector: Any) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def bind_sync_job(self, job_id: Any) -> None:
        self._job_id = str(job_id)

    def set_cancel_checker(self, checker: Optional[Callable[[], bool]]) -> None:
        self._cancel_checker = checker

    def set_progress_reporter(self, reporter: Optional[Callable[[dict[str, Any]], None]]) -> None:
        self._progress_reporter = reporter

    def raise_if_cancelled(self) -> None:
        if self._cancel_checker is not None and self._cancel_checker():
            from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError

            raise SyncCancelledError()

    def report_progress(self, phase: str, label: str, done: int, total: int, unit: str) -> None:
        if self._progress_reporter is None:
            return
        try:
            self._progress_reporter({
                "phase": phase,
                "phase_label": label,
                "message": f"Fetched {done} of {total} {unit}",
                "current": done,
                "total": total,
            })
        except Exception:
            logger.debug("ESPN progress reporter failed", exc_info=True)

    async def resolve_seed(self) -> Seed:
        settings = self.settings
        if settings.seed_mode == "list":
            return Seed(list(settings.listed_ids), [])
        if settings.seed_mode == "datatable":
            ids = table_event_ids(settings, self._session_factory, self._connector)
            if not ids:
                raise EspnConfigError("no ESPN event ids to load: the seed table's column is empty")
            return Seed(ids, [])
        return await anyio.to_thread.run_sync(
            lambda: scoreboard_seed(
                settings,
                raise_if_cancelled=self.raise_if_cancelled,
                report=lambda done, total: self.report_progress(
                    "listing_games", "Listing ESPN games", done, total, "days"
                ),
            )
        )

    def _writer(self) -> EspnTableWriter:
        if self._session_factory is None or self._connector is None:
            raise EspnConfigError("the connector runtime must be bound before the sync")
        return EspnTableWriter(self.settings, session_factory=self._session_factory,
                               connector=self._connector, job_id=self._job_id)

    def season_sync(self) -> SeasonSync:
        """The season sync of this run, which writes as it reads."""

        self._batched = sync = SeasonSync(self, self._writer())
        return sync

    def date_sync(self, seed: Seed) -> DateSync:
        """The sync of a date range too long to hold in memory, which writes as it reads."""

        self._batched = sync = DateSync(self, self._writer(), seed)
        return sync

    def fetch_game(self, event_id: str) -> LoadedGame:
        """Fetch and load one game. Blocking: run on a worker thread."""

        url, payload = fetch_summary(event_id, self.settings.league)
        return self.load_game(event_id, url, payload)

    def load_game(
        self, event_id: str, url: str, payload: dict[str, Any], *, discovered: bool = False
    ) -> LoadedGame:
        """Every requested table's rows for one game; :class:`EspnGameError` if any is missing.

        A ``discovered`` game is one a season sync found: its teams and rosters
        are the season's, already written from discovery, so the game adds none.
        """

        settings, league = self.settings, self.settings.league
        per_game_teams = settings.teams_table_name is not None and not discovered
        per_game_rosters = settings.rosters_table_name is not None and not discovered
        return LoadedGame(
            event_id=event_id,
            url=url,
            row=game_row(event_id, payload, league, video_id=settings.video_id),
            plays=plays_rows(event_id, payload, league) if settings.include_plays else [],
            teams=team_rows(event_id, payload, league) if per_game_teams else [],
            player_stats=(player_stat_rows(event_id, payload, league)
                          if settings.player_stats_table_name else []),
            win_probability=(win_probability_rows(event_id, payload, league)
                             if settings.win_probability_table_name else []),
            # Last: a roster is fetched only for a game every other table accepted.
            rosters=self._rosters.for_game(event_id, payload) if per_game_rosters else [],
        )

    def accept_games(
        self,
        games: list[LoadedGame],
        skipped: list[EspnGameError],
        not_final: list[dict[str, str]],
    ) -> None:
        self._games.extend(games)
        self._skipped.extend({"event_id": exc.event_id, "reason": exc.reason} for exc in skipped)
        self._not_final.extend(not_final)

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            check_reachable(self.settings.league)
        except Exception as exc:
            return False, self.categorize_error(exc).message
        return True, None

    def streams(self) -> list[Stream]:
        return [EspnPlaysStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return plays_source_path(self.settings)

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        games, skipped, not_final = self._games, self._skipped, self._not_final
        self._games, self._skipped, self._not_final = [], [], []
        # A later sync reads rosters afresh: they change during a season.
        self._rosters = RosterCache(self.settings.league)
        batched, self._batched = self._batched, None
        details: dict[str, Any] = {"tables": [], "games": [], "rosters": [],
                                   "skipped": skipped, "not_final": not_final}
        if batched is not None:
            details.update(batched.details())
            return {self.connector_type: details}
        if not games:
            return {self.connector_type: details}
        writer = EspnTableWriter(self.settings, session_factory=session_factory,
                                 connector=connector, job_id=self._job_id)
        rosters = {(roster.season, roster.team_id): roster
                   for game in games for roster in game.rosters}
        writer.write(games=games, rosters=list(rosters.values()))
        details["tables"] = writer.tables()
        details["rosters"] = [
            {"season": roster.season, "team_id": roster.team_id, "source_url": roster.url,
             "athletes": len(roster.rows)}
            for roster in rosters.values()
        ]
        details["games"] = [
            {
                "event_id": game.event_id,
                "source_url": game.url,
                "plays": len(game.plays),
                "player_stats": len(game.player_stats),
                "win_probability": len(game.win_probability),
            }
            for game in games
        ]
        return {self.connector_type: details}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return espn_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        message = truncate_error_message(exc)
        if isinstance(exc, (EspnGamesUnavailable, EspnGameError, EspnConfigError, EgressError,
                            EspnResponseError, EspnDiscoveryError, EspnRostersUnavailable)):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID, message=message, is_terminal=True
            )
        if isinstance(exc, EspnApiError):
            if exc.status in (403, 429):
                return ConnectorError.from_kind(ConnectorErrorKind.RATE_LIMITED, message=message)
            if exc.status >= 500:
                return ConnectorError.from_kind(ConnectorErrorKind.UPSTREAM_5XX, message=message)
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID, message=message, is_terminal=True
            )
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(ConnectorErrorKind.NETWORK, message=message)
        return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)


__all__ = [
    "CONNECTOR_TYPE",
    "EspnGamesUnavailable",
    "EspnPlaysStream",
    "EspnSource",
    "LoadedGame",
]
