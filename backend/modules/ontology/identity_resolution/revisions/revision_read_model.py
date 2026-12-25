"""Entity graph revision read-model statements.

The read model denormalizes the active revision into ``entities``: merged-away
members are archived (with the reason ``merge``), canonicals are restored, and
each canonical's properties and aliases are derived from its own values and its
members' (``revision_derived_survivors``). On a project-wide first activation that
is most of the table. Two things keep it from holding the database hostage:

- ``stage_read_model_membership_tables`` builds the membership temp tables
  (cheap: one effective-membership select) and is all the activation
  transaction needs; the integrity audit reads the projected archive state
  from those tables, and the revision commits before any entity is rewritten.
  Temp tables belong to the database connection, so the deferred apply
  re-stages them on a connection it pins for the whole rewrite.
- ``apply_read_model`` then runs every write in key-range batches over the
  temp tables. The caller decides the commit policy per batch (the
  resolution worker commits each batch; the synchronous admin path keeps one
  transaction) and is told after each batch, which both renders live counts
  and is the cooperative cancel probe. Every statement is idempotent, so an
  interrupted apply is finished by running it again.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import Protocol

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_derived_survivors import (
    AFFECTED_SURVIVORS_TABLE,
    stage_affected_survivors,
)
from backend.modules.ontology.identity_resolution.revisions.revision_memberships import (
    _previous_revision_has_no_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


class ActivationRunProgress(Protocol):
    """The slice of ``ResolutionRunProgress`` that revision activation drives.

    ``operation_progress_set`` and ``checkpoint`` double as the cancel probe:
    they raise ``ResolutionRunCancelled`` when an operator has cancelled the run.
    """

    def operation_start(
        self,
        operation: str,
        *,
        label: str,
        unit: str,
        total: int | None = None,
    ) -> None: ...

    def operation_progress_set(self, completed: int) -> None: ...

    def operation_clear(self) -> None: ...

    def checkpoint(self) -> None: ...


READ_MODEL_SYNC_KEY = "entity_read_model"
READ_MODEL_SYNC_PENDING = "pending"
READ_MODEL_SYNC_APPLIED = "applied"
# Deactivated before its rewrite ran; the successor folds every pair itself.
READ_MODEL_SYNC_SUPERSEDED = "superseded"


def mark_read_model_pending(
    revision: EntityGraphRevision,
    *,
    previous_revision_id: uuid.UUID | None,
) -> None:
    """Record, in the activation transaction, that the rewrite is still owed."""

    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        READ_MODEL_SYNC_KEY: {
            "status": READ_MODEL_SYNC_PENDING,
            "previous_revision_id": (
                str(previous_revision_id) if previous_revision_id is not None else None
            ),
        },
    }


def mark_read_model_status(
    revision: EntityGraphRevision, status: str, *, actor_id: uuid.UUID | None = None
) -> None:
    """Record the rewrite's state; ``actor_id`` names whose authority applied it."""
    state = dict((revision.metadata_json or {}).get(READ_MODEL_SYNC_KEY) or {})
    state["status"] = status
    state[f"{status}_at"] = utcnow().isoformat()
    if actor_id is not None:
        state[f"{status}_by"] = str(actor_id)
    revision.metadata_json = {**dict(revision.metadata_json or {}), READ_MODEL_SYNC_KEY: state}


def read_model_is_pending(revision: EntityGraphRevision) -> bool:
    state = (revision.metadata_json or {}).get(READ_MODEL_SYNC_KEY) or {}
    return state.get("status") == READ_MODEL_SYNC_PENDING


def read_model_is_applied(revision: EntityGraphRevision) -> bool:
    """Whether this revision's rewrite reached ``entities``.

    Revisions activated before the marker existed applied in-transaction, so
    no marker means applied. Pending and superseded both mean it never ran.
    """

    state = (revision.metadata_json or {}).get(READ_MODEL_SYNC_KEY)
    return state is None or state.get("status") == READ_MODEL_SYNC_APPLIED


def pending_previous_revision_id(revision: EntityGraphRevision) -> uuid.UUID | None:
    state = (revision.metadata_json or {}).get(READ_MODEL_SYNC_KEY) or {}
    raw = state.get("previous_revision_id")
    return uuid.UUID(str(raw)) if raw else None


@dataclass(frozen=True)
class ReadModelStaging:
    """Membership temp tables for one activation, valid for the session."""

    revision: EntityGraphRevision
    previous_revision_id: uuid.UUID | None
    # The previous active revision had memberships of its own, so members it
    # released must be restored.
    previous_has_memberships: bool
    # Those memberships were actually folded into entities. A predecessor
    # whose rewrite never ran (cancelled, crashed, superseded) leaves nothing
    # to subtract, so the fold covers every pair rather than the delta.
    previous_read_model_applied: bool
    archived_at: datetime


def read_model_params(staging: ReadModelStaging) -> dict[str, object]:
    return {
        "revision_id": staging.revision.id,
        "previous_revision_id": staging.previous_revision_id,
        "project_id": staging.revision.project_id,
        "tenant_id": staging.revision.tenant_id,
        "archived_at": staging.archived_at,
        "timestamp": utcnow(),
        "merge_reason": ARCHIVE_REASON_MERGE,
        "rewrite_branch_id": staging.revision.project_branch_id,
    }


TENANT_PREDICATE = """
      AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
           OR entity_row.tenant_id = :tenant_id)
"""

# The rows a rewrite may write. A branch revision rewrites only the branch's
# own rows: a Main row it resolves is hidden on the branch by its membership,
# and is rewritten on Main when a merge makes the branch's revision Main's
# (``merge_graph_revisions`` leaves that rewrite pending). Writing Main's row
# from a branch changed Main's view before any merge.
REWRITE_OWNER_PREDICATE = """
      AND (CAST(:rewrite_branch_id AS uuid) IS NULL
           OR entity_row.project_branch_id = CAST(:rewrite_branch_id AS uuid))
"""

READ_MODEL_TEMP_TABLES = (
    "tmp_entity_graph_new_merged_members",
    "tmp_entity_graph_previous_merged_members",
    "tmp_entity_graph_archive_members",
    "tmp_entity_graph_restore_previous_members",
    AFFECTED_SURVIVORS_TABLE,
)


def drop_read_model_temp_tables(session: Session) -> None:
    """Release the staging tables; they otherwise live as long as the connection."""

    for table_name in READ_MODEL_TEMP_TABLES:
        session.execute(text(f"DROP TABLE IF EXISTS {table_name}"))


def stage_read_model_membership_tables(
    session: Session,
    *,
    revision: EntityGraphRevision,
    previous_revision_id: uuid.UUID | None,
    stage_timings: dict[str, float] | None = None,
) -> ReadModelStaging:
    """Materialize the new and previous effective membership sets.

    Temp tables survive commits within the session, so one staging serves
    both the activation transaction (integrity audit) and the batched apply
    that follows it. Re-staging is idempotent: every table is dropped first.
    """

    previous = (
        session.get(EntityGraphRevision, previous_revision_id)
        if previous_revision_id is not None and previous_revision_id != revision.id
        else None
    )
    previous_has_memberships = (
        previous is not None
        and not _previous_revision_has_no_effective_memberships(
            session,
            previous_revision_id=previous.id,
        )
    )
    staging = ReadModelStaging(
        revision=revision,
        previous_revision_id=previous_revision_id,
        previous_has_memberships=previous_has_memberships,
        previous_read_model_applied=previous is not None and read_model_is_applied(previous),
        archived_at=revision.activated_at or utcnow(),
    )
    params = read_model_params(staging)
    started = perf_counter()
    drop_read_model_temp_tables(session)
    record_activation_stage_timing(stage_timings, "read_model.drop_temp_tables", started)
    started = perf_counter()
    session.execute(
        text(
            f"""
            WITH RECURSIVE
            {
                effective_revision_membership_cte(
                    revision_param="revision_id",
                    chain_name="new_revision_chain",
                    membership_name="new_merged_members",
                )
            }
            SELECT canonical_entity_id, member_entity_id
            INTO TEMPORARY tmp_entity_graph_new_merged_members
            FROM new_merged_members
            """
        ),
        params,
    )
    record_activation_stage_timing(stage_timings, "read_model.new_effective_members", started)
    started = perf_counter()
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_entity_graph_new_merged_members_pk
            ON tmp_entity_graph_new_merged_members (member_entity_id)
            """
        )
    )
    session.execute(
        text(
            """
            CREATE INDEX tmp_entity_graph_new_merged_members_canonical_idx
            ON tmp_entity_graph_new_merged_members (canonical_entity_id)
            """
        )
    )
    session.execute(text("ANALYZE tmp_entity_graph_new_merged_members"))
    record_activation_stage_timing(
        stage_timings, "read_model.new_effective_member_indexes", started
    )
    if staging.previous_has_memberships:
        started = perf_counter()
        session.execute(
            text(
                f"""
                WITH RECURSIVE
                {
                    effective_revision_membership_cte(
                        revision_param="previous_revision_id",
                        chain_name="previous_revision_chain",
                        membership_name="previous_merged_members",
                    )
                }
                SELECT canonical_entity_id, member_entity_id
                INTO TEMPORARY tmp_entity_graph_previous_merged_members
                FROM previous_merged_members
                """
            ),
            params,
        )
        session.execute(
            text(
                """
                CREATE UNIQUE INDEX tmp_entity_graph_previous_merged_members_pk
                ON tmp_entity_graph_previous_merged_members (member_entity_id)
                """
            )
        )
        session.execute(text("ANALYZE tmp_entity_graph_previous_merged_members"))
        record_activation_stage_timing(
            stage_timings, "read_model.previous_effective_members", started
        )
    started = perf_counter()
    session.execute(
        text(
            f"""
            SELECT new_member.member_entity_id
            INTO TEMPORARY tmp_entity_graph_archive_members
            FROM tmp_entity_graph_new_merged_members new_member
            JOIN entities AS entity_row
              ON entity_row.id = new_member.member_entity_id
            WHERE entity_row.project_id = :project_id
              {TENANT_PREDICATE}
              AND entity_row.archived_at IS NULL
            """
        ),
        params,
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_entity_graph_archive_members_pk
            ON tmp_entity_graph_archive_members (member_entity_id)
            """
        )
    )
    session.execute(text("ANALYZE tmp_entity_graph_archive_members"))
    if staging.previous_has_memberships:
        session.execute(
            text(
                f"""
                SELECT previous_member.member_entity_id
                INTO TEMPORARY tmp_entity_graph_restore_previous_members
                FROM tmp_entity_graph_previous_merged_members previous_member
                LEFT JOIN tmp_entity_graph_new_merged_members new_member
                  ON new_member.member_entity_id = previous_member.member_entity_id
                JOIN entities AS entity_row
                  ON entity_row.id = previous_member.member_entity_id
                WHERE entity_row.project_id = :project_id
                  {TENANT_PREDICATE}
                  AND new_member.member_entity_id IS NULL
                  AND entity_row.archived_at IS NOT NULL
                  AND entity_row.archived_reason = :merge_reason
                """
            ),
            params,
        )
        session.execute(
            text(
                """
                CREATE UNIQUE INDEX tmp_entity_graph_restore_previous_members_pk
                ON tmp_entity_graph_restore_previous_members (member_entity_id)
                """
            )
        )
        session.execute(text("ANALYZE tmp_entity_graph_restore_previous_members"))
    record_activation_stage_timing(
        stage_timings, "read_model.archive_and_restore_candidates", started
    )
    started = perf_counter()
    stage_affected_survivors(
        session,
        params=params,
        previous_pairs_applied=staging.previous_has_memberships
        and staging.previous_read_model_applied,
    )
    record_activation_stage_timing(stage_timings, "read_model.affected_survivors", started)
    return staging


@dataclass(frozen=True)
class ProjectedArchiveState:
    """SQL that reads ``archived_at`` as the staged rewrite will leave it.

    Lets the integrity audit run before the entity rewrite: a canonical that
    is archived today but restored by this activation, or a member released
    by it, must not fail the archived-endpoint gate. The joins are the same
    staging tables the apply consumes, so audit and rewrite share one
    definition; the CASE order mirrors the disjoint apply sets.
    """

    joins: str
    archived_at: str
    # ``archived_reason`` as the rewrite leaves it: members it retires read
    # ``merge`` (the apply writes it only on rows not already archived), rows
    # it makes canonical or restores lose their reason with their archive.
    archived_reason: str


def changed_membership_entity_ids(session: Session, staging: ReadModelStaging) -> set[uuid.UUID]:
    """Every entity whose answer changes in this activation, from the staging.

    A member whose survivor differs between the previous and new effective
    sets, with both its old and its new survivor. A checkpoint restates the
    same merges, so it changes nothing here.
    """

    if staging.previous_has_memberships:
        statement = """
            SELECT changed.entity_id
            FROM (
                SELECT new_member.member_entity_id AS member_id,
                       new_member.canonical_entity_id AS new_canonical,
                       previous_member.canonical_entity_id AS previous_canonical
                FROM tmp_entity_graph_new_merged_members new_member
                FULL JOIN tmp_entity_graph_previous_merged_members previous_member
                  ON previous_member.member_entity_id = new_member.member_entity_id
                WHERE new_member.canonical_entity_id
                      IS DISTINCT FROM previous_member.canonical_entity_id
            ) pair
            CROSS JOIN LATERAL (
                VALUES (pair.member_id), (pair.new_canonical), (pair.previous_canonical)
            ) AS changed(entity_id)
            WHERE changed.entity_id IS NOT NULL
        """
    else:
        statement = """
            SELECT changed.entity_id
            FROM tmp_entity_graph_new_merged_members new_member
            CROSS JOIN LATERAL (
                VALUES (new_member.member_entity_id), (new_member.canonical_entity_id)
            ) AS changed(entity_id)
            WHERE new_member.member_entity_id <> new_member.canonical_entity_id
        """
    return set(session.execute(text(statement)).scalars())


def projected_archive_state(
    staging: ReadModelStaging,
    *,
    not_archived_sql: str | None = None,
) -> ProjectedArchiveState:
    """``not_archived_sql`` is a trusted SQL predicate (never caller input)
    marking rows the audit must not see retired as new members; becoming
    canonical or being released still unarchives them."""
    joins = """
            LEFT JOIN (
                SELECT DISTINCT canonical_entity_id
                FROM tmp_entity_graph_new_merged_members
            ) projected_canonical ON projected_canonical.canonical_entity_id = e.id
            LEFT JOIN tmp_entity_graph_archive_members projected_archived
              ON projected_archived.member_entity_id = e.id
    """
    restore_previous = ""
    if staging.previous_has_memberships:
        joins += """
            LEFT JOIN tmp_entity_graph_restore_previous_members projected_restored
              ON projected_restored.member_entity_id = e.id
        """
        restore_previous = "WHEN projected_restored.member_entity_id IS NOT NULL THEN NULL"
    archive_exemption = f" AND NOT ({not_archived_sql})" if not_archived_sql else ""
    archived_at = f"""
            CASE
                WHEN projected_canonical.canonical_entity_id IS NOT NULL THEN NULL
                WHEN projected_archived.member_entity_id IS NOT NULL{archive_exemption}
                    THEN CAST(:projected_archived_at AS timestamptz)
                {restore_previous}
                ELSE e.archived_at
            END"""
    archived_reason = f"""
            CASE
                WHEN projected_canonical.canonical_entity_id IS NOT NULL THEN NULL
                WHEN projected_archived.member_entity_id IS NOT NULL{archive_exemption}
                    THEN CASE WHEN e.archived_at IS NULL
                        THEN '{ARCHIVE_REASON_MERGE}' ELSE e.archived_reason END
                {restore_previous}
                ELSE e.archived_reason
            END"""
    return ProjectedArchiveState(
        joins=joins, archived_at=archived_at, archived_reason=archived_reason
    )


def record_activation_stage_timing(
    stage_timings: dict[str, float] | None,
    stage_name: str,
    started: float,
) -> None:
    if stage_timings is not None:
        stage_timings[stage_name] = round(perf_counter() - started, 6)
