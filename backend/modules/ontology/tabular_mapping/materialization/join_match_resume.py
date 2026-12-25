"""Complete-only durable reuse of exact pre-hydration join matches."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationJoinPreparationCursor,
    TabularMaterializationPreparedJoinMatch,
)
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_cleanup import (
    delete_join_match_generation,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_context import (
    join_match_context_fingerprint,
    require_unchanged_join_match_context,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_integrity import (
    match_digest_valid,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_publish import (
    persist_join_matches,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    add_stage_sample,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch

_PAGE_ROWS = 5_000


def prepare_or_replay_join_matches(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun | None,
    source_mapping: TabularOntologyMapping | None,
    source_datatable: DataTable | None,
    target_mappings: Sequence[tuple[int, TabularOntologyMapping]],
    relationships: dict[int, dict[str, Any]],
    rows: RowSource,
    scratch: RunScratch | None,
    phase_checkpoint: Callable[[], None] | None,
    build_store: Callable[[], JoinTargetStore],
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> JoinTargetStore:
    """Reuse a complete exact match generation, or build and publish one."""

    capable = (
        run is not None
        and source_mapping is not None
        and source_datatable is not None
        and scratch is not None
        and phase_checkpoint is not None
        and session.get_bind().dialect.name == "postgresql"
        and rows.snapshot_token is not None
        and rows.snapshot_token.startswith("transaction:")
    )
    if capable:
        # The prepared match ledger contains raw identity values. Only the
        # system worker's owner connection may persist or read it; a governed
        # caller rebuilds from its pinned inputs rather than exposing scratch.
        with session.no_autoflush:
            capable = not bool(
                session.scalar(
                    text(
                        "SELECT row_security_active("
                        "'public.tabular_materialization_prepared_join_matches')"
                    )
                )
            )
    if not capable:
        return build_store()
    assert run is not None
    assert source_mapping is not None
    assert source_datatable is not None
    assert phase_checkpoint is not None

    fingerprint = join_match_context_fingerprint(
        session,
        source_mapping=source_mapping,
        source_datatable=source_datatable,
        target_mappings=target_mappings,
        relationships=relationships,
        rows=rows,
    )
    cursor = session.get(TabularMaterializationJoinPreparationCursor, run.id)
    if cursor is not None and _published_generation_is_exact(
        session,
        cursor=cursor,
        fingerprint=fingerprint,
        relationship_count=len(relationships),
        rows=rows,
        stage_timings_sec=stage_timings_sec,
    ):
        return _replay_generation(
            session,
            cursor=cursor,
            relationships=relationships,
            rows=rows,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
        )

    if cursor is not None:
        rows.record_event("runtime.relationship_join_match_invalidated", items=1)
        delete_join_match_generation(
            session,
            run_id=run.id,
            generation=cursor.generation,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
        )
        session.execute(
            delete(TabularMaterializationJoinPreparationCursor).where(
                col(TabularMaterializationJoinPreparationCursor.run_id) == run.id
            )
        )
        phase_checkpoint()

    generation = uuid.uuid4()
    cursor = TabularMaterializationJoinPreparationCursor(
        run_id=run.id,
        generation=generation,
        context_fingerprint=fingerprint,
        relationship_count=len(relationships),
        match_count=0,
        preparation_complete=False,
    )
    session.add(cursor)
    phase_checkpoint()
    store = build_store()
    try:
        expected_join_tables = {
            str(uuid.UUID(str(relationship["join_table_id"])))
            for relationship in relationships.values()
        }
        if set(store.input_snapshots) != expected_join_tables or not all(
            token is not None and token.startswith("transaction:")
            for token in store.input_snapshots.values()
        ):
            session.execute(
                delete(TabularMaterializationJoinPreparationCursor).where(
                    col(TabularMaterializationJoinPreparationCursor.run_id) == run.id
                )
            )
            phase_checkpoint()
            rows.record_event("runtime.relationship_join_match_reuse_unsupported", items=1)
            return store

        def require_context() -> None:
            require_unchanged_join_match_context(
                session,
                expected=fingerprint,
                source_mapping=source_mapping,
                source_datatable=source_datatable,
                target_mappings=target_mappings,
                relationships=relationships,
                rows=rows,
                pinned_join_snapshots=store.input_snapshots,
            )

        require_context()
        count, match_digest = persist_join_matches(
            session,
            store=store,
            run_id=run.id,
            generation=generation,
            fingerprint=fingerprint,
            page_size=_PAGE_ROWS,
            phase_checkpoint=phase_checkpoint,
            rows=rows,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
        )
        require_context()
        cursor.match_count = count
        cursor.match_digest = match_digest
        cursor.preparation_complete = True
        cursor.updated_at = utcnow()
        session.add(cursor)
        phase_checkpoint()
        rows.record_event("runtime.relationship_join_match_persisted", items=count)
        return store
    except BaseException:
        store.close()
        raise


def _published_generation_is_exact(
    session: Session,
    *,
    cursor: TabularMaterializationJoinPreparationCursor,
    fingerprint: str,
    relationship_count: int,
    rows: RowSource,
    stage_timings_sec: dict[str, float] | None,
) -> bool:
    if (
        not cursor.preparation_complete
        or cursor.context_fingerprint != fingerprint
        or cursor.relationship_count != relationship_count
        or cursor.match_count < 0
    ):
        return False
    started = start_stage()
    sql_started = start_stage()
    actual = session.scalar(
        select(func.count())
        .select_from(TabularMaterializationPreparedJoinMatch)
        .where(
            col(TabularMaterializationPreparedJoinMatch.run_id) == cursor.run_id,
            col(TabularMaterializationPreparedJoinMatch.generation) == cursor.generation,
        )
    )
    actual_count = int(actual or 0)
    if stage_timings_sec is not None:
        add_stage_sample(
            stage_timings_sec,
            "relationship_join_match_validate.sql_count",
            sql_started,
            items=actual_count,
        )
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_match_validate",
            started,
            items=actual_count,
        )
    rows.record_event("runtime.relationship_join_match_validate.rows", items=actual_count)
    return actual_count == cursor.match_count and match_digest_valid(
        session,
        run_id=cursor.run_id,
        generation=cursor.generation,
        fingerprint=fingerprint,
        expected=cursor.match_digest,
    )


def _replay_generation(
    session: Session,
    *,
    cursor: TabularMaterializationJoinPreparationCursor,
    relationships: dict[int, dict[str, Any]],
    rows: RowSource,
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> JoinTargetStore:
    started = start_stage()
    encoded_bytes = 0
    report_progress(progress_callback, "replaying_relationship_join_matches", 0, cursor.match_count)
    store = JoinTargetStore(relationships)
    store.set_cancellation_probe(
        (
            lambda: report_progress(
                progress_callback, "replaying_relationship_join_matches", 0, cursor.match_count
            )
        )
        if progress_callback is not None
        else None
    )

    def pages() -> Iterator[list[tuple[Any, ...]]]:
        nonlocal encoded_bytes
        query_started = start_stage()
        result = session.execute(
            select(
                col(TabularMaterializationPreparedJoinMatch.relationship_ordinal),
                col(TabularMaterializationPreparedJoinMatch.source_ordinal),
                col(TabularMaterializationPreparedJoinMatch.first_join_ordinal),
                col(TabularMaterializationPreparedJoinMatch.identity_hash),
                col(TabularMaterializationPreparedJoinMatch.identity_json),
                col(TabularMaterializationPreparedJoinMatch.valid_from_us),
                col(TabularMaterializationPreparedJoinMatch.valid_to_us),
            )
            .where(
                col(TabularMaterializationPreparedJoinMatch.run_id) == cursor.run_id,
                col(TabularMaterializationPreparedJoinMatch.generation) == cursor.generation,
            )
            .order_by(
                col(TabularMaterializationPreparedJoinMatch.relationship_ordinal),
                col(TabularMaterializationPreparedJoinMatch.source_ordinal),
                col(TabularMaterializationPreparedJoinMatch.first_join_ordinal),
            )
            .execution_options(stream_results=True, yield_per=_PAGE_ROWS)
        ).yield_per(_PAGE_ROWS)
        if stage_timings_sec is not None:
            add_stage_sample(
                stage_timings_sec,
                "relationship_join_match_replay.query_open",
                query_started,
                items=1,
            )
        loaded = 0
        try:
            while True:
                convert_started = start_stage()
                raw_page = result.fetchmany(_PAGE_ROWS)
                if not raw_page:
                    return
                page = []
                for (
                    rel_index,
                    row_index,
                    first_ordinal,
                    identity_hash,
                    identity,
                    start,
                    end,
                ) in raw_page:
                    identity_json = json.dumps(identity, sort_keys=True, separators=(",", ":"))
                    encoded_bytes += len(identity_json.encode("utf-8"))
                    page.append(
                        (
                            rel_index,
                            row_index,
                            first_ordinal,
                            identity_hash,
                            identity_json,
                            start,
                            end,
                        )
                    )
                loaded += len(page)
                if stage_timings_sec is not None:
                    add_stage_sample(
                        stage_timings_sec,
                        "relationship_join_match_replay.pg_fetch_convert_page",
                        convert_started,
                        items=len(page),
                    )
                report_progress(
                    progress_callback,
                    "replaying_relationship_join_matches",
                    loaded,
                    cursor.match_count,
                )
                yield page
        finally:
            result.close()

    def record_import_page(page_started: float, items: int) -> None:
        if stage_timings_sec is not None:
            add_stage_sample(
                stage_timings_sec,
                "relationship_join_match_replay.duckdb_import_page",
                page_started,
                items=items,
            )

    try:
        loaded = store.load_prepared_matches(
            pages(),
            page_loaded=record_import_page if stage_timings_sec is not None else None,
        )
        if loaded != cursor.match_count:
            raise RuntimeError(
                "published relationship join match generation became incomplete during replay"
            )
    except BaseException:
        store.close()
        raise
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_match_replay",
            started,
            items=loaded,
        )
    rows.record_event("runtime.relationship_join_match_replay.encoded_bytes", items=encoded_bytes)
    rows.record_event("runtime.relationship_join_match_reused", items=loaded)
    return store


__all__ = ["prepare_or_replay_join_matches"]
