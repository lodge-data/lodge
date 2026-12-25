"""The settled decisions a merge promotes, re-pointed and ranked per pair once.

Two decisions of one branch can name the same pair only after working copies
are re-pointed to their Main rows: one keyed by a working copy, one by the
logical id, which the branch's unique index keeps apart. Which of them reaches
Main must not depend on how the promotion is batched, so the whole queue is
staged (entity ids and ``pair_key`` re-pointed, Main visibility checked) and
ranked before the first batch (``WINNER_FIRST``):

- a person's decision (``human_decision_sql``) beats every other whatever
  their times: a run, holdback or contract sweep edited later is not another
  person deciding, and only that may change a human merge or cannot-link;
- an outcome (accepted, rejected) beats ``superseded`` whatever their times:
  superseded is a lifecycle marker ("superseded by exhausted resolution
  contract v27"), not a judgment about the pair;
- among outcomes, and among superseded decisions, the last edited wins; then
  a protected decision; then the lowest id;
- the winner is protected when any decision of the pair with the same status
  is (``promoted_protected``): an agreeing decision never loses protection.
 Only a decision Main held before this merge is never
overruled, and that is decided per batch against rows outside the queue
(``merge_resolution_history.plan_batch``).

Staging runs in chunks of the batch size, so no statement over the live tables
grows with the branch's review history; the ranking is one sort of the temp
table.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    RESOLUTION_DECISION_SUPERSEDED,
    human_decision_sql,
)
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_recheck import ENTITY_REMAP

SETTLED = (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    RESOLUTION_DECISION_SUPERSEDED,
)
#: Settled branch decisions, staged and ranked; ``winner_id`` is the pair's winner.
QUEUE = "_resolution_decision_queue"
_IDS = "_resolution_decision_ids"


#: A pair's decisions, winner first: a person's decision, then an outcome over
#: ``superseded``, then the last edit, then a protected decision, then the lowest id.
def rank_key(alias: str | None = None) -> str:
    """The rule's keys in order, higher wins (``WINNER_FIRST`` without the id)."""

    prefix = f"{alias}." if alias else ""
    return (
        f"{human_decision_sql(alias)}, "
        f"{prefix}status <> '{RESOLUTION_DECISION_SUPERSEDED}', "
        f"{prefix}updated_at, {prefix}protected"
    )


WINNER_FIRST = (
    f"{human_decision_sql()} DESC, "
    f"status <> '{RESOLUTION_DECISION_SUPERSEDED}' DESC, updated_at DESC, protected DESC, id"
)
PAIR = "tenant_id, project_id, entity_type_name, pair_key"
UUID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def remap_join(alias: str, column: str) -> str:
    return f"LEFT JOIN {ENTITY_REMAP} {alias} ON {alias}.working_id = {column} "


_STAGE = (
    "SELECT decision.id, decision.tenant_id, decision.project_id, decision.entity_type_name, "
    "decision.status, decision.protected, decision.resolution_disposition, "
    "decision.updated_at, decision.resolution_run_id, "
    "COALESCE(source.logical_id, decision.source_entity_id) AS source_entity_id, "
    "COALESCE(candidate.logical_id, decision.candidate_entity_id) AS candidate_entity_id, "
    "COALESCE(winner.logical_id, decision.winner_entity_id) AS winner_entity_id, "
    "COALESCE(retired.logical_id, decision.retired_entity_id) AS retired_entity_id, "
    # ``pair_key`` is normally ``types_identifiers.pair_key`` of two entity ids
    # (sorted as text, which is uuid byte order); an imported or legacy key of
    # another shape is kept as it is.
    "CASE WHEN left_id.value IS NULL THEN decision.pair_key ELSE "
    "LEAST(COALESCE(left_map.logical_id, left_id.value), "
    "COALESCE(right_map.logical_id, right_id.value))::text || ':' || "
    "GREATEST(COALESCE(left_map.logical_id, left_id.value), "
    "COALESCE(right_map.logical_id, right_id.value))::text END AS pair_key "
    "FROM entity_resolution_decisions decision "
    "CROSS JOIN LATERAL (SELECT CASE WHEN split_part(decision.pair_key, ':', 1) "
    f"~ '{UUID_PATTERN}' AND split_part(decision.pair_key, ':', 2) ~ '{UUID_PATTERN}' AND "
    "split_part(decision.pair_key, ':', 3) = '' THEN "
    "split_part(decision.pair_key, ':', 1)::uuid END AS value) left_id "
    "CROSS JOIN LATERAL (SELECT CASE WHEN left_id.value IS NOT NULL THEN "
    "split_part(decision.pair_key, ':', 2)::uuid END AS value) right_id "
    + remap_join("source", "decision.source_entity_id")
    + remap_join("candidate", "decision.candidate_entity_id")
    + remap_join("winner", "decision.winner_entity_id")
    + remap_join("retired", "decision.retired_entity_id")
    + remap_join("left_map", "left_id.value")
    + remap_join("right_map", "right_id.value")
    + "WHERE decision.id = ANY(:ids)"
)
#: Main can see every endpoint the promoted decision names.
_ELIGIBLE = " AND ".join(
    f"(staged.{column} IS NULL OR NOT EXISTS (SELECT 1 FROM entities entity WHERE "
    f"entity.id = staged.{column} AND NOT {main_owned_sql('entity', table='entities')}))"
    for column in ("source_entity_id", "candidate_entity_id", "winner_entity_id")
)


def stage_queue(
    session: Session, branch_id: uuid.UUID, *, on_commit_drop: bool, batch_size: int
) -> int:
    """Fill ``QUEUE`` from the branch's settled decisions; how many were queued.

    Reads ``ENTITY_REMAP``, which the caller builds (the flip's, or the
    repair's own over the member and its residual branch).
    """

    drop = "ON COMMIT DROP " if on_commit_drop else ""
    for table in (_IDS, QUEUE):
        session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {_IDS} {drop}AS SELECT id FROM entity_resolution_decisions "
            "WHERE project_branch_id = :branch AND status = ANY(:settled)"
        ),
        {"branch": branch_id, "settled": list(SETTLED)},
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {_IDS} (id)"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {QUEUE} {drop}AS SELECT staged.*, true AS eligible, "
            "NULL::uuid AS winner_id, NULL::boolean AS promoted_protected "
            f"FROM ({_STAGE}) staged WITH NO DATA"
        ).bindparams(uuid_array("ids")),
        {"ids": []},
    )
    after: uuid.UUID | None = None
    while True:
        ids = list(
            session.execute(
                text(
                    f"SELECT id FROM {_IDS} WHERE (CAST(:after AS uuid) IS NULL OR id > :after) "
                    "ORDER BY id LIMIT :limit"
                ),
                {"after": after, "limit": batch_size},
            ).scalars()
        )
        if not ids:
            break
        session.execute(
            text(
                f"INSERT INTO {QUEUE} SELECT staged.*, {_ELIGIBLE} AS eligible, NULL::uuid, "
                f"NULL::boolean FROM ({_STAGE}) staged"
            ).bindparams(uuid_array("ids")),
            {"ids": ids},
        )
        after = ids[-1]
    session.execute(text(f"ALTER TABLE {QUEUE} ADD PRIMARY KEY (id)"))
    session.execute(
        text(
            f"UPDATE {QUEUE} queued SET winner_id = ranked.first FROM (SELECT id, "
            f"first_value(id) OVER (PARTITION BY {PAIR} ORDER BY {WINNER_FIRST}) AS first "
            f"FROM {QUEUE} WHERE eligible) ranked WHERE queued.id = ranked.id"
        )
    )
    session.execute(
        text(
            f"UPDATE {QUEUE} winner SET promoted_protected = EXISTS (SELECT 1 FROM {QUEUE} "
            "agreeing WHERE agreeing.winner_id = winner.id AND agreeing.status = winner.status "
            "AND agreeing.protected) WHERE winner.id = winner.winner_id"
        )
    )
    session.execute(text(f"ANALYZE {QUEUE}"))
    session.execute(text(f"DROP TABLE {_IDS}"))
    return int(session.execute(text(f"SELECT count(*) FROM {QUEUE}")).scalar_one())


__all__ = [
    "PAIR",
    "QUEUE",
    "SETTLED",
    "UUID_PATTERN",
    "WINNER_FIRST",
    "rank_key",
    "remap_join",
    "stage_queue",
]
