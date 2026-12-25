"""Which games a sync loads: listed ids, a table column, or scoreboard days."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from backend.core.connectors.sources.espn.client import fetch_scoreboard
from backend.core.connectors.sources.espn.config import (
    MAX_EVENTS_PER_SYNC,
    EspnConfig,
    EspnConfigError,
    event_ids,
)

if TYPE_CHECKING:
    from sqlmodel import Session


@dataclass(frozen=True)
class Seed:
    """The games to load, and the scoreboard games left out because they are not final."""

    event_ids: list[str]
    not_final: list[dict[str, str]]


def table_event_ids(
    config: EspnConfig, session_factory: Callable[[], Session] | None, connector: Any
) -> list[str]:
    """Event ids from the configured column of a live table in the connector's project."""

    if session_factory is None or connector is None:
        raise EspnConfigError(
            "seed_mode='datatable' needs the connector runtime bound before the sync"
        )
    from backend.core.tables.storage.tiered_read import TieredReadError, open_row_stream
    from backend.models.tables.data_tables import DataTable

    with session_factory() as session:
        table = session.get(DataTable, config.seed_datatable_id)
        if (
            table is None
            or table.archived_at is not None
            or table.project_id != connector.project_id
            or table.tenant_id != connector.tenant_id
        ):
            raise EspnConfigError(
                f"seed DataTable {config.seed_datatable_id} is not a live table in this project"
            )
        column = str(config.seed_column)
        try:
            # Decode only the seed column, batch by batch.
            with open_row_stream(session, table) as stream:
                if column not in stream.columns:
                    raise EspnConfigError(
                        f"seed DataTable {table.id} has no column "
                        f"{column!r}. Its columns are {stream.columns}"
                    )
                assert stream.iter_columns is not None
                return event_ids(
                    _first_cells(stream.iter_columns([column])),
                    where=f"seed column {column!r}",
                )
        except TieredReadError as exc:
            raise EspnConfigError(f"seed DataTable {table.id} could not be read: {exc}") from exc


def scoreboard_seed(
    config: EspnConfig,
    *,
    raise_if_cancelled: Callable[[], None],
    report: Callable[[int, int], None],
) -> Seed:
    """Every final game ESPN files on the configured days, in date order."""

    assert config.start_date is not None and config.end_date is not None
    days = (config.end_date - config.start_date).days + 1
    final: dict[str, None] = {}
    not_final: dict[str, dict[str, str]] = {}
    for offset in range(days):
        raise_if_cancelled()
        day = config.start_date + timedelta(days=offset)
        for event in fetch_scoreboard(config.league, day, config.scoreboard_group):
            if event.completed:
                final[event.event_id] = None
                not_final.pop(event.event_id, None)
            elif event.event_id not in final:
                not_final[event.event_id] = {"event_id": event.event_id, "status": event.status}
        if len(final) > MAX_EVENTS_PER_SYNC:
            raise EspnConfigError(
                f"{config.start_date.isoformat()} to {config.end_date.isoformat()} holds more "
                f"than {MAX_EVENTS_PER_SYNC} final games, the most one sync loads. "
                "Narrow the date range"
            )
        report(offset + 1, days)
    return Seed(list(final), list(not_final.values()))


def _first_cells(batches: Iterator[list[tuple[Any, ...]]]) -> Iterator[Any]:
    for batch in batches:
        for cells in batch:
            yield cells[0]


__all__ = ["Seed", "scoreboard_seed", "table_event_ids"]
