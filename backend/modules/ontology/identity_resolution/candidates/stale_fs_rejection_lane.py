"""Pairs a stale binary Fellegi-Sunter revision rejected, offered for re-judging.

The blocking lanes only release a stale FS rejection (``STALE_FS_REJECTION_SQL``)
when they happen to produce that pair again. Many never come back: the pair was
blocked under an earlier blocking configuration, or reached only after its
nearer neighbours were settled. Left there, the rejection stands forever, even
though the revision that made it is known to be wrong about some pairs.

So a run that adjudicates with M3 or the LLM judge reads those pairs straight
from the decision table, as one more candidate lane. They go through the same
scoring path as blocked pairs: the current FS re-scores each one first, a
DISTINCT it still reaches is re-stamped with the current revision, and only the
rest reach the adjudicator. The decision upsert then replaces the stale row
whatever the verdict, so each pair is offered once.

Only pairs whose two entities are both still live and in the run's type scope
are offered. A pair one of whose sides has since been merged away cannot be
scored; its rejection keeps standing, and is never counted as work to do.
"""

from __future__ import annotations

import math
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    settled_decision_branch_sql,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    STALE_FS_REJECTION_SQL,
    stale_fs_rejection_params,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    type_scope_predicate,
)

STALE_FS_REJECTION_LANE = "stale_fs_rejection"
# Pairs per shard. One shard is one statement and one durable candidate partition.
SHARD_SIZE = 5_000


def _live_stale_pairs_sql(select_list: str, *, sharded: bool) -> str:
    shard_filter = (
        """
          AND (((hashtext(decision.pair_key) % :shard_count) + :shard_count)
               % :shard_count) = :shard_index"""
        if sharded
        else ""
    )
    return f"""
        SELECT {select_list}
        FROM entity_resolution_decisions decision
        JOIN entities source ON source.id = decision.source_entity_id
        JOIN entities candidate ON candidate.id = decision.candidate_entity_id
        WHERE decision.project_id = :project_id
          AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND {settled_decision_branch_sql("decision")}
          AND (
            :entity_type_name = '*'
            OR decision.entity_type_name = :entity_type_name
            OR decision.entity_type_name = '*'
          )
          AND {STALE_FS_REJECTION_SQL}
          AND decision.pair_key = LEAST(source.id::text, candidate.id::text)
              || ':' || GREATEST(source.id::text, candidate.id::text)
          AND source.project_id = :project_id
          AND candidate.project_id = :project_id
          AND {tenant_predicate_sql("source")}
          AND {tenant_predicate_sql("candidate")}
          AND source.archived_at IS NULL
          AND candidate.archived_at IS NULL
          AND {type_scope_predicate("source")}
          AND {type_scope_predicate("candidate")}{shard_filter}
    """


def _params(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    scope: TypeCandidateScope,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type_name": entity_type_name,
        **stale_fs_rejection_params(),
        **scope.sql_params(),
    }


def live_stale_fs_rejection_count(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    scope: TypeCandidateScope,
) -> int:
    """How many stale FS rejections between two live, in-scope entities remain."""

    return int(
        session.execute(
            text(_live_stale_pairs_sql("count(*)", sharded=False)),
            _params(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type_name=entity_type_name,
                scope=scope,
            ),
        ).scalar()
        or 0
    )


def live_stale_fs_rejections_exist(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    scope: TypeCandidateScope,
) -> bool:
    return bool(
        session.execute(
            text(f"SELECT EXISTS ({_live_stale_pairs_sql('1', sharded=False)})"),
            _params(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type_name=entity_type_name,
                scope=scope,
            ),
        ).scalar()
    )


def stale_fs_rejection_shard_count(pair_count: int) -> int:
    return math.ceil(pair_count / SHARD_SIZE)


def stale_fs_rejection_shard_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    scope: TypeCandidateScope,
    shard_count: int,
    shard_index: int,
) -> BlockedCandidatePairsResult:
    """The live stale FS rejections that hash into one shard."""

    rows = session.execute(
        text(
            _live_stale_pairs_sql(
                "decision.pair_key, source.id AS source_id, candidate.id AS candidate_id",
                sharded=True,
            )
            + "\n        ORDER BY decision.pair_key"
        ),
        {
            **_params(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type_name=entity_type_name,
                scope=scope,
            ),
            "shard_count": shard_count,
            "shard_index": shard_index,
        },
    ).all()
    pair_keys = [str(row.pair_key) for row in rows]
    entity_ids = {row.source_id for row in rows} | {row.candidate_id for row in rows}
    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        stats={
            "source": STALE_FS_REJECTION_LANE,
            "stale_fs_rejection_shard_index": shard_index,
            "stale_fs_rejection_shard_count": shard_count,
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            "candidate_pairs_truncated": False,
        },
    )


__all__ = [
    "STALE_FS_REJECTION_LANE",
    "live_stale_fs_rejection_count",
    "live_stale_fs_rejections_exist",
    "stale_fs_rejection_shard_count",
    "stale_fs_rejection_shard_pairs",
]
