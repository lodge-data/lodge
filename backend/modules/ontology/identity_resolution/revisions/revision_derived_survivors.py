"""Survivor values derived at activation instead of accumulated into the row.

A survivor shows its own properties and aliases plus those of the members
whose record requirement lets them fold (none, or exactly the survivor's).
Folding used to gap-fill the stored row and never take anything back, so a
split left the released member's values on the survivor. Now every activation
recomputes each survivor whose membership changed:

1. Strip what an earlier activation folded. ``entities.fold_provenance`` names,
   for each folded property, alias and time-series name, the member it came
   from and a hash of the value as folded. An entry is stripped only while the
   stored value still hashes the same (a value the survivor has since been
   given by its own source stays) and only while the member row still exists
   (a purged member's values stay: nothing else holds them).
2. Fill from the current members in member id order. The survivor's own value
   wins, and the first member by id supplies a name two members share, so the
   result depends on the membership and not on the order merges arrived in.
3. Record what step 2 filled.

Recomputing is idempotent: step 1 returns the survivor's own values, and step 2
adds the same fills. A member that left the cluster contributes nothing to
step 2, which is the split. The member's own row is never touched.

Only components that changed are recomputed. Staging records them in
``tmp_entity_graph_affected_survivors``: the canonicals of every pair this
activation added or released relative to the previous revision. When the
previous revision's rewrite never ran, its pairs were never folded and the
delta says nothing, so every new canonical and every entity that still holds
fold provenance is recomputed instead.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

AFFECTED_SURVIVORS_TABLE = "tmp_entity_graph_affected_survivors"


def stage_affected_survivors(
    session: Session,
    *,
    params: dict[str, object],
    previous_pairs_applied: bool,
) -> None:
    """Record the survivors this activation must recompute.

    ``previous_pairs_applied`` is true when the previous revision had
    memberships and its rewrite reached ``entities``, so the previous pairs
    (``tmp_entity_graph_previous_merged_members``) describe what is folded.
    """

    if previous_pairs_applied:
        affected = """
            SELECT new_member.canonical_entity_id
            FROM tmp_entity_graph_new_merged_members new_member
            LEFT JOIN tmp_entity_graph_previous_merged_members previous_member
              ON previous_member.member_entity_id = new_member.member_entity_id
             AND previous_member.canonical_entity_id = new_member.canonical_entity_id
            WHERE previous_member.member_entity_id IS NULL
            UNION
            SELECT previous_member.canonical_entity_id
            FROM tmp_entity_graph_previous_merged_members previous_member
            LEFT JOIN tmp_entity_graph_new_merged_members new_member
              ON new_member.member_entity_id = previous_member.member_entity_id
             AND new_member.canonical_entity_id = previous_member.canonical_entity_id
            WHERE new_member.member_entity_id IS NULL
        """
    else:
        affected = """
            SELECT canonical_entity_id FROM tmp_entity_graph_new_merged_members
            UNION
            SELECT entity_row.id
            FROM entities entity_row
            WHERE entity_row.project_id = :project_id
              AND entity_row.fold_provenance IS NOT NULL
        """
    session.execute(
        text(
            f"SELECT canonical_entity_id INTO TEMPORARY {AFFECTED_SURVIVORS_TABLE} "
            f"FROM ({affected}) a"
        ),
        params,
    )
    session.execute(
        text(
            f"CREATE UNIQUE INDEX {AFFECTED_SURVIVORS_TABLE}_pk "
            f"ON {AFFECTED_SURVIVORS_TABLE} (canonical_entity_id)"
        )
    )
    session.execute(text(f"ANALYZE {AFFECTED_SURVIVORS_TABLE}"))


def affected_survivors_hold_profile_edits(session: Session) -> bool:
    """Whether any survivor to recompute holds profile edits folded from a member."""

    return bool(
        session.execute(
            text(
                f"""
                SELECT EXISTS (
                    SELECT 1
                    FROM {AFFECTED_SURVIVORS_TABLE} affected
                    JOIN entities AS entity_row ON entity_row.id = affected.canonical_entity_id
                    WHERE jsonb_typeof(entity_row.fold_provenance) = 'object'
                      AND EXISTS (
                          SELECT 1
                          FROM jsonb_object_keys(entity_row.fold_provenance) AS provenance_key
                          WHERE provenance_key LIKE 'profile:%'
                      )
                )
                """
            )
        ).scalar()
    )


def unfold_profile_edits_sql(
    *, tenant_predicate: str, owner_predicate: str, batch_predicate: str
) -> str:
    """The batched statement that takes a released member's profile edits back out.

    Only survivors holding profile provenance are visited. The function
    removes the entries whose member is not among the survivor's current
    members, then refolds the remaining members' edits into the gaps.
    """

    return f"""
        SELECT lodge_unfold_entity_profile_edits(
            :project_id,
            entity_row.id,
            ARRAY(
                SELECT merged_member.member_entity_id
                FROM tmp_entity_graph_new_merged_members merged_member
                WHERE merged_member.canonical_entity_id = entity_row.id
                ORDER BY merged_member.member_entity_id
            )
        )
        FROM (
            SELECT canonical_entity_id
            FROM {AFFECTED_SURVIVORS_TABLE}
            WHERE TRUE {batch_predicate}
        ) affected
        JOIN entities AS entity_row ON entity_row.id = affected.canonical_entity_id
        WHERE entity_row.project_id = :project_id
          {tenant_predicate}
          {owner_predicate}
          AND jsonb_typeof(entity_row.fold_provenance) = 'object'
          AND EXISTS (
              SELECT 1
              FROM jsonb_object_keys(entity_row.fold_provenance) AS provenance_key
              WHERE provenance_key LIKE 'profile:%'
          )
        """


__all__ = [
    "AFFECTED_SURVIVORS_TABLE",
    "affected_survivors_hold_profile_edits",
    "stage_affected_survivors",
    "unfold_profile_edits_sql",
]
