"""Fenced publication of ordered prepared join matches."""

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.core.io.postgres_copy import PreserializedJson, copy_insert_mapping_rows
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedJoinMatch,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_integrity import (
    canonical_identity_json,
    new_match_digest,
    update_match_digest,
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

_MATCH_COLUMNS = (
    "run_id",
    "generation",
    "relationship_ordinal",
    "source_ordinal",
    "first_join_ordinal",
    "identity_hash",
    "identity_json",
    "valid_from_us",
    "valid_to_us",
)


def persist_join_matches(
    session: Session,
    *,
    store: JoinTargetStore,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    fingerprint: str,
    page_size: int,
    phase_checkpoint: Callable[[], None],
    rows: RowSource,
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> tuple[int, str]:
    started = start_stage()
    count = encoded_bytes = 0
    integrity = new_match_digest(run_id, generation, fingerprint)
    total = store.match_count()
    report_progress(progress_callback, "persisting_relationship_join_matches", 0, total)
    for page in store.match_batches(batch_size=page_size):
        encode_started = start_stage()
        payloads = []
        for rel_index, row_index, first_ordinal, identity_hash, identity_json, start, end in page:
            identity = canonical_identity_json(str(identity_json))
            update_match_digest(
                integrity,
                (rel_index, row_index, first_ordinal, identity_hash, identity, start, end),
            )
            encoded_bytes += len(str(identity_json).encode("utf-8"))
            payloads.append(
                {
                    "run_id": run_id,
                    "generation": generation,
                    "relationship_ordinal": rel_index,
                    "source_ordinal": row_index,
                    "first_join_ordinal": first_ordinal,
                    "identity_hash": identity_hash,
                    "identity_json": PreserializedJson(identity),
                    "valid_from_us": start,
                    "valid_to_us": end,
                }
            )
        if stage_timings_sec is not None:
            add_stage_sample(
                stage_timings_sec,
                "relationship_join_match_persist.encode_page",
                encode_started,
                items=len(payloads),
            )
        copy_started = start_stage()
        copy_insert_mapping_rows(
            session,
            table_name=TabularMaterializationPreparedJoinMatch.__tablename__,
            column_names=_MATCH_COLUMNS,
            rows=payloads,
            json_columns=("identity_json",),
        )
        if stage_timings_sec is not None:
            add_stage_sample(
                stage_timings_sec,
                "relationship_join_match_persist.copy_page",
                copy_started,
                items=len(payloads),
            )
        count += len(payloads)
        commit_started = start_stage()
        phase_checkpoint()
        if stage_timings_sec is not None:
            add_stage_sample(
                stage_timings_sec,
                "relationship_join_match_persist.commit_page",
                commit_started,
                items=len(payloads),
            )
        report_progress(progress_callback, "persisting_relationship_join_matches", count, total)
    if count != total:
        raise RuntimeError("relationship join match store changed during publication")
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_match_persist",
            started,
            items=count,
        )
    rows.record_event("runtime.relationship_join_match_persist.encoded_bytes", items=encoded_bytes)
    return count, integrity.hexdigest()
