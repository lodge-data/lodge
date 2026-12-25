"""Recorded survivor elections: write them set-based, read them back (G6).

A cluster's survivor is the id every other record holds, so it is elected once
and then kept. This module is the record of that choice:

* ``record_revision_elections`` runs at activation, after the revision's
  memberships are final (self-loop holdback and chain closure included), and
  writes one row per cluster the revision touched.
* ``carry_forward_elections`` copies the effective elections into a checkpoint,
  which has no parent to inherit them from, so it never ranks.
* ``effective_elections`` reads a revision's elections: the nearest ancestor
  row for each survivor that is still the canonical end of a cluster.

Every statement is set-based. Activation runs on projects with hundreds of
thousands of memberships, so nothing here loops over rows in Python.

Which clusters a revision touched, and why each survivor holds:

* ``inherited``: the survivor was already a canonical end of the election
  source's effective memberships. The row carries the original election's
  decision and ``elected_in_revision_id`` so the first reason is not lost.
* ``human_decision``: not inherited, and a person's accepted decision in one of
  the revision's rows names the survivor as its keeper. This is also how a
  person changes a survivor: the old survivor becomes a member of the new one
  in the same revision, which is the ordinary membership redirect.
* ``ranked``: neither. The compiler chose it, from the decision's winner or the
  ranking in ``survivor_ranking``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.knowledge.entity_resolution_decisions import human_decision_sql
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.knowledge.identity_resolution_elections import (
    ELECTION_REASON_HUMAN_DECISION,
    ELECTION_REASON_INHERITED,
    ELECTION_REASON_RANKED,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    effective_memberships_certified,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

#: Metadata key naming the revision whose elections a parentless replay (an
#: operator repair) follows, because it has no parent to inherit them from.
ELECTION_SOURCE_METADATA_KEY = "election_source_revision_id"

# Ancestry of the election source, newest first by revision number. A parent
# is always numbered below its child, which also ends a corrupt parent cycle.
# Staying inside the project keeps a corrupt parent link from reading another
# project's elections.
_ELECTION_CHAIN_CTE = """
election_chain AS (
    SELECT revision.id, revision.parent_revision_id, revision.revision_number
    FROM entity_graph_revisions revision
    WHERE revision.id = :source_revision_id
    UNION ALL
    SELECT parent.id, parent.parent_revision_id, parent.revision_number
    FROM entity_graph_revisions parent
    JOIN election_chain child ON child.parent_revision_id = parent.id
    WHERE parent.revision_number < child.revision_number
      AND parent.project_id = :project_id
)
"""


# The nearest ancestor row for the survivor in the driving row. One probe of
# the survivor index per survivor, so the cost follows the survivors touched and
# the plan cannot turn into a rescan of every election in the chain.
_PREVIOUS_ELECTION_JOIN = """
LEFT JOIN LATERAL (
    SELECT election.revision_id, election.reason, election.elected_in_revision_id,
           election.source_decision_id
    FROM entity_graph_revision_elections election
    JOIN election_chain chain ON chain.id = election.revision_id
    WHERE election.survivor_entity_id = {survivor}.survivor_entity_id
    ORDER BY chain.revision_number DESC
    LIMIT 1
) previous ON TRUE
"""


def _previous_election_join(survivor_relation: str) -> str:
    return _PREVIOUS_ELECTION_JOIN.format(survivor=survivor_relation)


_INSERT_ELECTION_SQL = """
INSERT INTO entity_graph_revision_elections (
    id, tenant_id, created_at, updated_at, revision_id, survivor_entity_id,
    reason, source_decision_id, elected_in_revision_id
)
"""

# The clusters this revision touched and, for each, the newest person decision
# in its rows that names the survivor as keeper.
_TOUCHED_CTE = f"""
touched AS (
    SELECT
        membership.canonical_entity_id AS survivor_entity_id,
        (
            array_agg(decision.id ORDER BY decision.decided_at DESC NULLS LAST, decision.id)
            FILTER (
                WHERE decision.winner_entity_id = membership.canonical_entity_id
                  AND {human_decision_sql("decision")}
            )
        )[1] AS human_decision_id
    FROM entity_graph_revision_memberships membership
    LEFT JOIN entity_resolution_decisions decision
      ON decision.id = membership.source_decision_id
    WHERE membership.revision_id = :revision_id
      AND membership.membership_status = 'merged'
      AND membership.canonical_entity_id IS NOT NULL
      AND membership.canonical_entity_id != membership.member_entity_id
      -- A canonical that this revision itself merges away is no survivor.
      AND NOT EXISTS (
          SELECT 1
          FROM entity_graph_revision_memberships merged_away
          WHERE merged_away.revision_id = membership.revision_id
            AND merged_away.member_entity_id = membership.canonical_entity_id
            AND merged_away.membership_status = 'merged'
            AND merged_away.canonical_entity_id IS NOT NULL
            AND merged_away.canonical_entity_id != merged_away.member_entity_id
      )
    GROUP BY membership.canonical_entity_id
)
"""

_TOUCHED_SURVIVORS_SQL = "SELECT touched.survivor_entity_id FROM touched"

# When the source's effective set is persisted, the touched survivors that were
# already canonical are a probe of that table by (revision, canonical), not a
# walk or a full read of the effective set.
_PROBE_SOURCE_SURVIVORS_CTE = f"""
source_survivors AS (
    SELECT DISTINCT persisted.canonical_entity_id AS survivor_entity_id
    FROM entity_graph_effective_memberships persisted
    WHERE persisted.revision_id = :source_revision_id
      AND persisted.canonical_entity_id = ANY(ARRAY({_TOUCHED_SURVIVORS_SQL}))
      AND persisted.canonical_entity_id != persisted.member_entity_id
)
"""

# A source with no persisted set (a draft, a checkpoint parent, a revision from
# before the store) answers from the full effective walk.
_WALK_SOURCE_SURVIVORS_CTE = f"""
source_survivors AS (
    SELECT DISTINCT source_member.canonical_entity_id AS survivor_entity_id
    FROM source_members source_member
    WHERE source_member.canonical_entity_id = ANY(ARRAY({_TOUCHED_SURVIVORS_SQL}))
)
"""

# Whether each touched survivor was already one, decided once by a hashed
# semi-join against the source's survivors.
_CLASSIFIED_CTE = """
classified AS MATERIALIZED (
    SELECT touched.*,
           touched.survivor_entity_id IN (
               SELECT survivor_entity_id FROM source_survivors
           ) AS is_inherited
    FROM touched
)
"""

_RECORD_SELECT_SQL = f"""
{_INSERT_ELECTION_SQL}
SELECT
    gen_random_uuid(), :tenant_id, now(), now(), :revision_id,
    touched.survivor_entity_id,
    CASE
        WHEN is_inherited THEN '{ELECTION_REASON_INHERITED}'
        WHEN touched.human_decision_id IS NOT NULL THEN '{ELECTION_REASON_HUMAN_DECISION}'
        ELSE '{ELECTION_REASON_RANKED}'
    END,
    CASE
        WHEN is_inherited THEN previous.source_decision_id
        ELSE touched.human_decision_id
    END,
    CASE
        WHEN is_inherited
        THEN COALESCE(previous.elected_in_revision_id, previous.revision_id)
        ELSE CAST(:revision_id AS uuid)
    END
FROM classified touched
{_previous_election_join("touched")}
"""

_RECORD_PROBE_SQL = f"""
WITH RECURSIVE
{_ELECTION_CHAIN_CTE},
{_TOUCHED_CTE},
{_PROBE_SOURCE_SURVIVORS_CTE},
{_CLASSIFIED_CTE}
{_RECORD_SELECT_SQL}
"""

_RECORD_WALK_SQL = f"""
WITH RECURSIVE
{
    effective_revision_membership_cte(
        revision_param="source_revision_id",
        chain_name="source_membership_chain",
        membership_name="source_members",
    )
},
{_ELECTION_CHAIN_CTE},
{_TOUCHED_CTE},
{_WALK_SOURCE_SURVIVORS_CTE},
{_CLASSIFIED_CTE}
{_RECORD_SELECT_SQL}
"""

_CARRY_FORWARD_SQL = f"""
WITH RECURSIVE
{_ELECTION_CHAIN_CTE},
survivors AS (
    SELECT DISTINCT membership.canonical_entity_id AS survivor_entity_id
    FROM entity_graph_revision_memberships membership
    WHERE membership.revision_id = :revision_id
      AND membership.membership_status = 'merged'
      AND membership.canonical_entity_id IS NOT NULL
      AND membership.canonical_entity_id != membership.member_entity_id
)
{_INSERT_ELECTION_SQL}
SELECT
    gen_random_uuid(), :tenant_id, now(), now(), :revision_id,
    survivors.survivor_entity_id,
    COALESCE(previous.reason, '{ELECTION_REASON_INHERITED}'),
    previous.source_decision_id,
    -- A survivor with no recorded election predates recording: unknown.
    COALESCE(previous.elected_in_revision_id, previous.revision_id)
FROM survivors
{_previous_election_join("survivors")}
"""

_EFFECTIVE_SQL = f"""
WITH RECURSIVE
{
    effective_revision_membership_cte(
        revision_param="source_revision_id",
        chain_name="source_membership_chain",
        membership_name="source_members",
    )
},
{_ELECTION_CHAIN_CTE},
survivors AS (
    SELECT DISTINCT source_member.canonical_entity_id AS survivor_entity_id
    FROM source_members source_member
    WHERE (
        CAST(:survivor_ids AS uuid[]) IS NULL
        OR source_member.canonical_entity_id = ANY(CAST(:survivor_ids AS uuid[]))
    )
)
SELECT
    survivors.survivor_entity_id,
    previous.revision_id AS recorded_in_revision_id,
    COALESCE(previous.reason, '{ELECTION_REASON_INHERITED}') AS reason,
    previous.source_decision_id,
    COALESCE(previous.elected_in_revision_id, previous.revision_id) AS elected_in_revision_id
FROM survivors
{_previous_election_join("survivors")}
"""


@dataclass(frozen=True)
class ElectionRecord:
    """A revision's effective election for one cluster."""

    survivor_entity_id: uuid.UUID
    reason: str
    source_decision_id: uuid.UUID | None
    #: The revision that made the election; None when it predates recording.
    elected_in_revision_id: uuid.UUID | None
    #: False when no row records the survivor (a revision from before
    #: recording): it is a survivor because it is a canonical end, and it is
    #: reported as inherited.
    recorded: bool


def election_source_revision_id(
    session: Session, revision: EntityGraphRevision
) -> uuid.UUID | None:
    """The revision whose elections ``revision`` inherits or replays.

    A revision with a parent inherits the parent's. A parentless replay (an
    operator repair) names its source in metadata, and that name is checked:
    the source must exist, belong to the same project and tenant, and be Main's
    or the current branch's, as a checkpoint's source must be.
    """

    if revision.parent_revision_id is not None:
        return revision.parent_revision_id
    named = (revision.metadata_json or {}).get(ELECTION_SOURCE_METADATA_KEY)
    if not named:
        return None
    try:
        source_id = uuid.UUID(str(named))
    except ValueError as exc:
        raise IdentityResolutionError(
            f"revision {revision.id} names an invalid election source {named!r}"
        ) from exc
    source = session.get(EntityGraphRevision, source_id)
    if (
        source is None
        or source.project_id != revision.project_id
        or source.tenant_id != revision.tenant_id
        or not (is_owned_by(source, None) or is_owned_by(source, current_project_branch_id()))
    ):
        raise IdentityResolutionError(
            f"revision {revision.id} names election source {source_id}, which is not a "
            "revision of the same project and branch scope"
        )
    return source_id


def _clear_revision_elections(session: Session, revision: EntityGraphRevision) -> None:
    session.execute(
        text("DELETE FROM entity_graph_revision_elections WHERE revision_id = :revision_id"),
        {"revision_id": revision.id},
    )


def record_revision_elections(session: Session, *, revision: EntityGraphRevision) -> int:
    """Record the survivors of the clusters ``revision`` touched; return the count.

    Idempotent: a forced re-activation recomputes the same rows from the same
    immutable ancestors.
    """

    _clear_revision_elections(session, revision)
    source_revision_id = election_source_revision_id(session, revision)
    statement = (
        _RECORD_PROBE_SQL
        if effective_memberships_certified(session, revision_id=source_revision_id)
        else _RECORD_WALK_SQL
    )
    result = session.execute(
        text(statement),
        {
            "revision_id": revision.id,
            "project_id": revision.project_id,
            "tenant_id": revision.tenant_id,
            "source_revision_id": source_revision_id,
        },
    )
    return int(getattr(result, "rowcount", 0) or 0)


def carry_forward_elections(
    session: Session,
    *,
    revision: EntityGraphRevision,
    source_revision_id: uuid.UUID,
) -> int:
    """Copy the source's effective elections into a checkpoint revision.

    A checkpoint restates every membership as its own row and has no parent, so
    the chain behind it no longer applies. Reasons and provenance are copied
    as they were: the checkpoint carries elections forward and never ranks.
    """

    _clear_revision_elections(session, revision)
    result = session.execute(
        text(_CARRY_FORWARD_SQL),
        {
            "revision_id": revision.id,
            "project_id": revision.project_id,
            "tenant_id": revision.tenant_id,
            "source_revision_id": source_revision_id,
        },
    )
    return int(getattr(result, "rowcount", 0) or 0)


def effective_elections(
    session: Session,
    *,
    revision_id: uuid.UUID | None,
    project_id: uuid.UUID,
    survivor_ids: list[uuid.UUID] | None = None,
) -> list[ElectionRecord]:
    """The survivors of ``revision_id``'s clusters, optionally among ``survivor_ids``.

    A survivor is the canonical end of a cluster in the revision's effective
    memberships, so a survivor merged away or whose cluster was retracted is
    not returned even if an ancestor recorded it.
    """

    if revision_id is None or survivor_ids == []:
        return []
    rows: list[Any] = list(
        session.execute(
            text(_EFFECTIVE_SQL),
            {
                "source_revision_id": revision_id,
                "project_id": project_id,
                "survivor_ids": survivor_ids,
            },
        )
    )
    return [
        ElectionRecord(
            survivor_entity_id=row.survivor_entity_id,
            reason=row.reason,
            source_decision_id=row.source_decision_id,
            elected_in_revision_id=row.elected_in_revision_id,
            recorded=row.recorded_in_revision_id is not None,
        )
        for row in rows
    ]


__all__ = [
    "ELECTION_SOURCE_METADATA_KEY",
    "ElectionRecord",
    "carry_forward_elections",
    "effective_elections",
    "election_source_revision_id",
    "record_revision_elections",
]
