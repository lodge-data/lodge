"""Evidence checks for entity graph revision decision inputs."""

from __future__ import annotations

import uuid

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import RESOLUTION_DECISION_ACCEPTED

# Wildcard-contract decisions are stamped entity_type_name '*' while claims
# carry the concrete entity type, so the claim-type match is skipped for '*'.
_STALE_HARD_IDENTIFIER_DECISION_PREDICATE_SQL = """
d.source_kind = 'hard_identifier'
AND (
    NOT EXISTS (
        SELECT 1
        FROM entity_identifier_claims claim
        WHERE claim.project_id = d.project_id
          AND ((d.tenant_id IS NULL AND claim.tenant_id IS NULL)
               OR claim.tenant_id = d.tenant_id)
          AND claim.entity_id = d.winner_entity_id
          AND (d.entity_type_name = '*'
               OR claim.entity_type_name = d.entity_type_name)
          AND claim.namespace_name = d.evidence_label
          AND claim.normalized_value = d.evidence_value
          AND claim.revoked_at IS NULL
    )
    OR (
        -- The retired-side claim check only holds while the retired entity
        -- still exists (pre-apply run compiles). After the accepted merge
        -- hard-deletes the victim, its claims are SET NULL'd and this branch
        -- would be unconditionally stale for every applied merge.
        --
        -- A correlated scalar lookup, not EXISTS: the planner pulls a bare
        -- ``EXISTS (... WHERE id = d.retired_entity_id)`` up into an ANY
        -- subplan and, under this OR, walked the whole entities primary key
        -- once per decision -- minutes of CPU per compile on a large
        -- project. The scalar form is one keyed primary-key probe per row.
        (
            SELECT retired_row.id FROM entities retired_row
            WHERE retired_row.id = d.retired_entity_id
        ) IS NOT NULL
        AND NOT EXISTS (
            SELECT 1
            FROM entity_identifier_claims claim
            WHERE claim.project_id = d.project_id
              AND ((d.tenant_id IS NULL AND claim.tenant_id IS NULL)
                   OR claim.tenant_id = d.tenant_id)
              AND claim.entity_id = d.retired_entity_id
              AND (d.entity_type_name = '*'
                   OR claim.entity_type_name = d.entity_type_name)
              AND claim.namespace_name = d.evidence_label
              AND claim.normalized_value = d.evidence_value
              AND claim.revoked_at IS NULL
        )
    )
)
"""


def stale_hard_identifier_decision_count(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_run_ids: list[uuid.UUID],
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None = None,
) -> int:
    """Accepted hard-identifier decisions whose WINNER claim was revoked.

    A hard-identifier merge is only as good as the identifier claim it stood
    on; if that claim has since been revoked (or vanished) on the surviving
    winner, the decision's evidence is stale and the revision must not build
    on it. The WINNER's claim is always checked; the retired entity is
    hard-deleted by the applied merge (its claims are SET NULL'd), so the
    retired-side claim check is scoped to decisions whose retired entity
    still exists (pre-apply run compiles); checking it unconditionally was
    the same post-merge false-fail as the deleted missing-endpoint preflight.
    """

    total = 0
    decision_ids = _normalized_decision_ids(
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
    )
    params = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "accepted_status": RESOLUTION_DECISION_ACCEPTED,
    }
    if source_run_ids:
        total += int(
            session.execute(
                text(
                    f"""
                    SELECT count(*)::bigint
                    FROM entity_resolution_decisions d
                    WHERE d.resolution_run_id IN :source_run_ids
                      AND d.status = :accepted_status
                      AND d.project_id = :project_id
                      AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                           OR d.tenant_id = :tenant_id)
                      AND d.winner_entity_id IS NOT NULL
                      AND d.retired_entity_id IS NOT NULL
                      AND {_STALE_HARD_IDENTIFIER_DECISION_PREDICATE_SQL}
                    """
                ).bindparams(bindparam("source_run_ids", expanding=True)),
                {**params, "source_run_ids": source_run_ids},
            ).one()[0]
            or 0
        )
    if decision_ids:
        total += int(
            session.execute(
                text(
                    f"""
                    SELECT count(*)::bigint
                    FROM entity_resolution_decisions d
                    WHERE d.id IN :source_decision_ids
                      AND d.status = :accepted_status
                      AND d.project_id = :project_id
                      AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                           OR d.tenant_id = :tenant_id)
                      AND d.winner_entity_id IS NOT NULL
                      AND d.retired_entity_id IS NOT NULL
                      AND {_STALE_HARD_IDENTIFIER_DECISION_PREDICATE_SQL}
                    """
                ).bindparams(bindparam("source_decision_ids", expanding=True)),
                {**params, "source_decision_ids": decision_ids},
            ).one()[0]
            or 0
        )
    return total


def evidence_decision_scope(
    *,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None,
    evidence_decision_ids: list[uuid.UUID] | None,
) -> tuple[uuid.UUID | None, list[uuid.UUID] | None]:
    """The decisions whose hard-identifier evidence a revision must verify.

    ``evidence_decision_ids`` names the decisions a revision newly applies; a
    repair's other sources are merges its source graph already holds, checked
    when first compiled. ``None`` means every source decision is checked.
    """

    if evidence_decision_ids is None:
        return source_decision_id, source_decision_ids
    return None, evidence_decision_ids


def _normalized_decision_ids(
    *,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_decision_ids or [])
    if source_decision_id is not None:
        values.append(source_decision_id)
    return list(dict.fromkeys(values))


__all__ = [
    "evidence_decision_scope",
    "stale_hard_identifier_decision_count",
]
