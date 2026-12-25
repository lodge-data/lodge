"""Persistence for resolution decisions derived from candidates."""

from __future__ import annotations

import json
import logging
import uuid
from itertools import groupby
from operator import attrgetter
from time import perf_counter
from typing import Iterator

from sqlalchemy import text
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session

from backend.config import settings
from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.decisions.decision_links_sql import (
    _CREATE_DECISION_LINK_TABLE_SQL,
    _LINK_EXISTING_TERMINAL_DECISIONS_STATEMENT,
    _SELECT_DECISION_LINK_COUNT_SQL,
    _SELECT_DECISION_LINKS_SQL,
    _SELECT_RETIRED_PAIR_KEYS_SQL,
    _TRUNCATE_DECISION_LINK_TABLE_SQL,
    _UPDATE_CANDIDATE_LINKS_SQL,
)
from backend.modules.ontology.identity_resolution.decisions.decision_timings import (
    record_decision_stage_timing,
)
from backend.modules.ontology.identity_resolution.decisions.decisions_sql import (
    _ANALYZE_CANDIDATE_INPUT_TABLE_SQL,
    _CANDIDATE_INPUT_COLUMNS,
    _CREATE_CANDIDATE_INPUT_TABLE_SQL,
    _INSERT_CANDIDATE_INPUT_SQL,
    _TRUNCATE_CANDIDATE_INPUT_TABLE_SQL,
    _UPSERT_DECISIONS_STATEMENT,
)
from backend.modules.ontology.identity_resolution.model_result_origin import (
    MODEL_RESULT_ORIGIN,
    model_origin_for_run,
)

logger = logging.getLogger(__name__)


def _write_candidate_decisions(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
    apply_auto_merge: bool,
    stage_timings: dict[str, float] | None = None,
) -> int:
    if not candidates:
        return 0

    batch_size = settings.resolution_decision_write_batch_size
    if len(candidates) <= batch_size:
        return _write_candidate_decision_batch(
            session,
            run=run,
            candidates=candidates,
            actor_id=actor_id,
            apply_auto_merge=apply_auto_merge,
            stage_timings=stage_timings,
        )

    logger.info(
        "persisting %d resolution candidates in bounded batches (batch_size=%d, run=%s)",
        len(candidates),
        batch_size,
        run.id,
    )
    written = 0
    for batch in _pair_complete_candidate_batches(candidates, batch_size=batch_size):
        batch_timings: dict[str, float] = {}
        written += _write_candidate_decision_batch(
            session,
            run=run,
            candidates=batch,
            actor_id=actor_id,
            apply_auto_merge=apply_auto_merge,
            stage_timings=batch_timings,
        )
        if stage_timings is not None:
            for name, seconds in batch_timings.items():
                stage_timings[name] = round(stage_timings.get(name, 0.0) + seconds, 6)
    return written


def _pair_complete_candidate_batches(
    candidates: list[EntityResolutionCandidate],
    *,
    batch_size: int,
) -> Iterator[list[EntityResolutionCandidate]]:
    """Yield bounded batches while keeping all candidates for one pair together."""

    batch: list[EntityResolutionCandidate] = []
    ordered = sorted(candidates, key=attrgetter("pair_key"))
    for _, grouped in groupby(ordered, key=attrgetter("pair_key")):
        pair_candidates = list(grouped)
        if batch and len(batch) + len(pair_candidates) > batch_size:
            yield batch
            batch = []
        batch.extend(pair_candidates)
    if batch:
        yield batch


def _write_candidate_decision_batch(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
    apply_auto_merge: bool,
    stage_timings: dict[str, float] | None = None,
) -> int:
    if not candidates:
        return 0

    params = {
        "run_id": run.id,
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "entity_type_name": run.entity_type_name,
        "project_branch_id": current_project_branch_id(),
        "actor_id": actor_id,
        "apply_auto_merge": apply_auto_merge,
        "timestamp": utcnow(),
        "auto_action": RESOLUTION_CANDIDATE_AUTO_MERGE,
        "cannot_link_action": RESOLUTION_CANDIDATE_CANNOT_LINK,
        "review_action": RESOLUTION_CANDIDATE_REVIEW,
        "accepted_status": RESOLUTION_DECISION_ACCEPTED,
        "proposed_status": RESOLUTION_DECISION_PROPOSED,
        "rejected_status": RESOLUTION_DECISION_REJECTED,
    }
    stage_started = perf_counter()
    session.execute(text(_CREATE_DECISION_LINK_TABLE_SQL))
    session.execute(text(_CREATE_CANDIDATE_INPUT_TABLE_SQL))
    session.execute(text(_TRUNCATE_DECISION_LINK_TABLE_SQL))
    session.execute(text(_TRUNCATE_CANDIDATE_INPUT_TABLE_SQL))
    record_decision_stage_timing(stage_timings, "prepare_tables", stage_started)
    stage_started = perf_counter()
    _stage_candidate_inputs(session, candidates=candidates, origin=model_origin_for_run(run))
    record_decision_stage_timing(stage_timings, "stage_candidate_inputs", stage_started)
    stage_started = perf_counter()
    session.execute(text(_ANALYZE_CANDIDATE_INPUT_TABLE_SQL))
    record_decision_stage_timing(stage_timings, "analyze_candidate_inputs", stage_started)
    stage_started = perf_counter()
    session.execute(_UPSERT_DECISIONS_STATEMENT, params)
    record_decision_stage_timing(stage_timings, "upsert_decisions", stage_started)
    relevant_actions = {
        RESOLUTION_CANDIDATE_AUTO_MERGE,
        RESOLUTION_CANDIDATE_CANNOT_LINK,
        RESOLUTION_CANDIDATE_REVIEW,
    }
    expected_link_count = len(
        {candidate.pair_key for candidate in candidates if candidate.action in relevant_actions}
    )
    stage_started = perf_counter()
    link_count = session.execute(text(_SELECT_DECISION_LINK_COUNT_SQL)).one().link_count
    record_decision_stage_timing(stage_timings, "count_decision_links", stage_started)
    if int(link_count or 0) < expected_link_count:
        stage_started = perf_counter()
        session.execute(_LINK_EXISTING_TERMINAL_DECISIONS_STATEMENT, params)
        record_decision_stage_timing(
            stage_timings,
            "link_existing_terminal_decisions",
            stage_started,
        )
    stage_started = perf_counter()
    session.execute(text(_UPDATE_CANDIDATE_LINKS_SQL), params)
    record_decision_stage_timing(stage_timings, "update_candidate_links", stage_started)
    stage_started = perf_counter()
    rows = session.execute(text(_SELECT_DECISION_LINKS_SQL)).all()
    record_decision_stage_timing(stage_timings, "select_decision_links", stage_started)

    stage_started = perf_counter()
    decision_ids_by_pair_key = {row.pair_key: row.decision_id for row in rows}
    # Pairs whose entities were retired by concurrent operator repairs are
    # skipped by the upsert (the pair is moot); excuse their missing links
    # instead of treating them as an upsert failure.
    retired_pair_keys = {
        row.pair_key for row in session.execute(text(_SELECT_RETIRED_PAIR_KEYS_SQL), params).all()
    }
    missing_pair_keys: set[str] = set()
    skipped_retired = 0
    written = 0
    for candidate in candidates:
        if candidate.action not in relevant_actions:
            continue
        decision_id = decision_ids_by_pair_key.get(candidate.pair_key)
        if decision_id is None:
            if candidate.pair_key in retired_pair_keys:
                skipped_retired += 1
                continue
            missing_pair_keys.add(candidate.pair_key)
            continue
        written += 1
        set_committed_value(candidate, "decision_id", decision_id)
    if missing_pair_keys:
        sample = ", ".join(sorted(missing_pair_keys)[:5])
        raise RuntimeError(
            f"decision upsert did not return {len(missing_pair_keys)} pairs: {sample}"
        )
    if skipped_retired:
        logger.info(
            "skipped %d decision pair(s) whose entities were retired by "
            "concurrent repairs mid-run (run=%s)",
            skipped_retired,
            run.id,
        )
    record_decision_stage_timing(stage_timings, "apply_decision_links", stage_started)
    stage_started = perf_counter()
    session.flush()
    record_decision_stage_timing(stage_timings, "flush", stage_started)
    return written


def _write_streamed_candidate_decisions(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
    stage_timings: dict[str, float],
) -> int:
    stage_started = perf_counter()
    written = _write_candidate_decisions(
        session,
        run=run,
        candidates=candidates,
        actor_id=actor_id,
        apply_auto_merge=False,
    )
    stage_timings["streamed_decision_write"] = round(
        stage_timings.get("streamed_decision_write", 0.0) + perf_counter() - stage_started,
        6,
    )
    return written


def _stage_candidate_inputs(
    session: Session,
    *,
    candidates: list[EntityResolutionCandidate],
    origin: dict | None,
) -> None:
    rows = [
        (
            candidate.id,
            candidate.run_id,
            candidate.tenant_id,
            candidate.project_id,
            candidate.entity_type_name,
            candidate.pair_key,
            candidate.source_entity_id,
            candidate.candidate_entity_id,
            candidate.source_kind,
            candidate.score,
            candidate.action,
            candidate.explanation,
            json.dumps(
                {
                    **{
                        key: value
                        for key, value in (candidate.evidence or {}).items()
                        if key != MODEL_RESULT_ORIGIN
                    },
                    **({MODEL_RESULT_ORIGIN: origin} if origin is not None else {}),
                }
            ),
        )
        for candidate in candidates
    ]
    if session.get_bind().dialect.name == "postgresql":
        copy_insert_text_rows(
            session,
            table_name="tmp_entity_resolution_candidate_inputs",
            column_names=_CANDIDATE_INPUT_COLUMNS,
            rows=rows,
        )
        return
    session.execute(
        text(_INSERT_CANDIDATE_INPUT_SQL),
        [
            {column_name: row[index] for index, column_name in enumerate(_CANDIDATE_INPUT_COLUMNS)}
            for row in rows
        ],
    )
