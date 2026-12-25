"""Bounded cursor over spill-backed join relationship targets."""

from __future__ import annotations

import json
import uuid
from collections import deque
from collections.abc import Iterator
from itertools import islice
from typing import TYPE_CHECKING, Any

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    TARGET_ENTITY_FIELDS,
    RelationshipSpec,
    from_micros,
    insert_arrow_rows,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
        JoinTargetStore,
    )


# A single source row may have millions of targets. Bound transfer by matches,
# not only by the number of source rows covered by one DuckDB query.
MATCH_ROWS_PER_FETCH = 1_024

_RawResolution = tuple[
    int,
    str,
    str,
    int | None,
    int | None,
    str | None,
    str | None,
    str | None,
]
_Resolution = tuple[
    dict[str, Any],
    Entity | _EntityEndpointRef | None,
    tuple[Any, Any] | None,
]


class JoinTargetCursor:
    """Stream ordered matches while retaining at most one fetch batch."""

    def __init__(self, store: JoinTargetStore, spec: RelationshipSpec, *, page_size: int) -> None:
        self.store = store
        self._spec = spec
        self._page_size = page_size
        self._result: Any = None
        self._buffer: deque[_RawResolution] = deque()
        self._last_requested = -1
        self._iterating = False
        self._current_interval: tuple[int, str, tuple[Any, Any] | None] | None = None

    @property
    def rel_index(self) -> int:
        return self._spec.rel_index

    def records(self, row_index: int) -> Iterator[_Resolution]:
        """Yield one row's targets, endpoint refs, and valid-time windows."""

        if self._iterating:
            raise RelationshipTargetResolutionError(
                "join target cursor does not support concurrent iteration"
            )
        # Normal materialization asks for source rows in order. Keep one
        # ordered database result alive across that walk; fetchmany in
        # _next_raw bounds the Python side without paying one SQL query per
        # source page. A rewind (resume/random access) starts a fresh result
        # at the requested row and preserves the historical behavior.
        if self._result is None or row_index <= self._last_requested:
            self._start_page(row_index)
        self._last_requested = row_index
        self._iterating = True
        try:
            while raw := self._next_raw():
                raw_row_index = int(raw[0])
                if raw_row_index < row_index:
                    continue
                if raw_row_index > row_index:
                    self._buffer.appendleft(raw)
                    return
                record = self._record(raw)
                self._current_interval = (row_index, raw[1], record[2])
                yield record
        except RelationshipTargetResolutionError:
            raise
        except Exception as exc:
            raise RelationshipTargetResolutionError(
                f"join target cursor failed at source row {row_index}"
            ) from exc
        finally:
            self._iterating = False

    def resolutions(
        self, row_index: int
    ) -> Iterator[tuple[dict[str, Any], Entity | _EntityEndpointRef | None]]:
        for identity, target, _interval in self.records(row_index):
            yield identity, target

    def record_batches(
        self, row_index: int, *, batch_size: int = 5_000
    ) -> Iterator[list[_Resolution]]:
        """Yield decoded matches once in bounded edge-write windows."""

        records = self.records(row_index)
        while batch := list(islice(records, batch_size)):
            yield batch

    def interval(self, row_index: int, identity_hash: str) -> tuple[Any, Any] | None:
        current = self._current_interval
        if current is None or current[0] != row_index or current[1] != identity_hash:
            raise RelationshipTargetResolutionError(
                "join interval requested outside the active target record"
            )
        return current[2]

    def target_row_key_batches(
        self, target_datatable_id: uuid.UUID, *, batch_size: int = 5000
    ) -> Iterator[list[str]]:
        """Stream row keys without constructing a run-wide set."""

        for identity_batch in self.identity_batches(batch_size=batch_size):
            yield [
                _row_key(target_datatable_id, self._identity(identity_json))
                for _identity_hash, identity_json in identity_batch
            ]

    def identity_batches(self, batch_size: int = 5000) -> Iterator[list[tuple[str, str]]]:
        """Stream each distinct target identity in re-entrant keyset pages.

        Hydration writes resolved endpoints back through this cursor's DuckDB
        connection between yielded pages. A live ``fetchmany`` result cannot
        survive that write: DuckDB attaches the result to the connection and
        the INSERT replaces it. Keyset pages finish each SELECT before yielding,
        so endpoint writes cannot corrupt the next page.
        """

        after_hash = ""
        while True:
            result = self.store.execute_guarded(
                """
                SELECT identity_hash, identity_json
                FROM matched
                WHERE rel_index = ? AND identity_hash > ?
                QUALIFY row_number() OVER (
                    PARTITION BY identity_hash
                    ORDER BY row_index, first_ordinal
                ) = 1
                ORDER BY identity_hash
                LIMIT ?
                """,
                [self._spec.rel_index, after_hash, batch_size],
            )
            batch = self.store.fetchmany_guarded(result, batch_size)
            if not batch:
                return
            yield batch
            after_hash = str(batch[-1][0])

    def add_target_entities(self, endpoints: list[tuple[str, _EntityEndpointRef]]) -> None:
        if not endpoints:
            return
        insert_arrow_rows(
            self.store,
            "target_entities",
            TARGET_ENTITY_FIELDS,
            [
                (
                    self._spec.rel_index,
                    identity_hash,
                    str(endpoint.id),
                    str(endpoint.project_id),
                    "" if endpoint.tenant_id is None else str(endpoint.tenant_id),
                )
                for identity_hash, endpoint in endpoints
            ],
        )

    def _start_page(self, first_row_index: int) -> None:
        self._buffer.clear()
        try:
            self._result = self.store.execute_guarded(
                """
                SELECT matched.row_index, matched.identity_hash, matched.identity_json,
                       matched.valid_from_us, matched.valid_to_us,
                       target.entity_id, target.project_id, target.tenant_id
                FROM matched
                LEFT JOIN target_entities target
                  ON target.rel_index = matched.rel_index
                 AND target.identity_hash = matched.identity_hash
                WHERE matched.rel_index = ?
                  AND matched.row_index >= ?
                ORDER BY matched.row_index, matched.first_ordinal
                """,
                [self._spec.rel_index, first_row_index],
            )
        except Exception as exc:
            raise RelationshipTargetResolutionError(
                f"join target page could not start at source row {first_row_index}"
            ) from exc

    def _next_raw(self) -> _RawResolution | None:
        if not self._buffer:
            rows = self.store.fetchmany_guarded(self._result, MATCH_ROWS_PER_FETCH)
            if not rows:
                return None
            self._buffer.extend(rows)
        return self._buffer.popleft()

    def _record(self, raw: _RawResolution) -> _Resolution:
        (
            _row_index,
            _identity_hash,
            identity_json,
            valid_from_us,
            valid_to_us,
            entity_id,
            project_id,
            tenant_id,
        ) = raw
        identity = self._identity(identity_json)
        target = (
            None
            if entity_id is None
            else _EntityEndpointRef(
                id=uuid.UUID(str(entity_id)),
                project_id=uuid.UUID(str(project_id)),
                tenant_id=None if not tenant_id else uuid.UUID(str(tenant_id)),
            )
        )
        interval = (
            (from_micros(valid_from_us), from_micros(valid_to_us))
            if self._spec.has_interval
            else None
        )
        return identity, target, interval

    def _identity(self, identity_json: str) -> dict[str, Any]:
        loaded = json.loads(identity_json)
        return {column: loaded[column] for column in self._spec.target_columns}


__all__ = ["MATCH_ROWS_PER_FETCH", "JoinTargetCursor"]
