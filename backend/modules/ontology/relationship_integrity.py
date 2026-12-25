"""Revision-time relationship repairs and public integrity collectors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    current_project_branch_id,
    exact_branch_predicate_sql,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.relationship_integrity_read import (
    relationship_integrity_row,
    set_relationship_integrity_work_mem,
    stage_relationship_branch_replacements,
    stage_relationship_endpoint_memberships,
)
from backend.modules.ontology.resolution.decision_merge import DISTINCT_OUTCOME
from backend.modules.project_branches.copy_on_write_bulk import ensure_working_copies


def suppress_revision_specialization_self_loop_relationships(
    session: Session,
    *,
    revision: Any,
) -> int:
    """Suppress accepted specialization edges made redundant by a revision.

    Identity canonicalization can turn an accepted ``specialization_of`` edge
    into ``canonical_entity -> canonical_entity``. That edge no longer conveys
    a facet relationship; it is redundant evidence that the two endpoint rows
    now resolve to the same canonical entity. Other relationship types remain
    integrity failures because silently dropping them could hide a bad merge.
    """

    project = session.get(Project, revision.project_id)
    if project is None:
        raise ValueError("project not found")
    if revision.project_branch_id != current_project_branch_id():
        raise ValueError("revision is outside the current branch scope")
    set_relationship_integrity_work_mem(session)
    stage_relationship_endpoint_memberships(
        session,
        project,
        active_revision_id=revision.id,
    )
    stage_relationship_branch_replacements(session, include_memberships=True)
    suppressed = 0
    while True:
        ids = list(
            session.execute(
                text(f"""
            SELECT r.id FROM entity_relationships r
            LEFT JOIN tmp_relationship_audit_endpoint_memberships from_m
              ON from_m.member_entity_id = r.from_entity_id
            LEFT JOIN tmp_relationship_audit_endpoint_memberships to_m
              ON to_m.member_entity_id = r.to_entity_id
            LEFT JOIN tmp_relationship_audit_branch_replacements from_br
              ON from_br.source_entity_id = COALESCE(
                  from_m.canonical_entity_id, r.from_entity_id
              )
            LEFT JOIN tmp_relationship_audit_branch_replacements to_br
              ON to_br.source_entity_id = COALESCE(
                  to_m.canonical_entity_id, r.to_entity_id
              )
            WHERE r.project_id = :project_id
              AND r.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
              AND r.review_status = 'accepted'
              AND r.relationship_type = 'specialization_of'
              AND COALESCE(
                  from_br.visible_entity_id,
                  from_m.canonical_entity_id,
                  r.from_entity_id
              ) = COALESCE(
                  to_br.visible_entity_id,
                  to_m.canonical_entity_id,
                  r.to_entity_id
              )
            ORDER BY r.id LIMIT 500
        """),
                {
                    "project_id": project.id,
                    "tenant_id": project.tenant_id,
                    **branch_scope_sql_params(),
                },
            ).scalars()
        )
        if not ids:
            return suppressed
        rows = session.exec(
            select(EntityRelationship).where(
                col(EntityRelationship.id).in_(ids),
                EntityRelationship.project_id == project.id,
            )
        ).all()
        if len(rows) != len(ids):
            raise ValueError("relationship visibility changed during revision activation")
        working = ensure_working_copies(
            session,
            rows,
            resource_kind="relationship",
            display_name=lambda row: row.relationship_type,
        )
        for row in working:
            row.review_status = "suppressed"
            row.properties = {
                **dict(row.properties or {}),
                "identity_resolution_suppression": {
                    "reason": "canonical_specialization_self_loop",
                    "revision_id": str(revision.id),
                },
            }
            session.add(row)
        session.flush()
        suppressed += len(working)


def suppress_revision_branch_duplicate_self_loop_relationships(
    session: Session,
    *,
    revision: Any,
) -> int:
    """Suppress edges between a Main entity and its live branch copy.

    Those two ids are the same team. Overlay resolves them to one canonical,
    so the edge is a self-loop. Hold-back cannot retract the ancestor
    membership that already joined them, and failing the whole revision for
    that leftover would discard every other merge in the pass.
    """

    project = session.get(Project, revision.project_id)
    if project is None:
        raise ValueError("project not found")
    if revision.project_branch_id != current_project_branch_id():
        raise ValueError("revision is outside the current branch scope")
    set_relationship_integrity_work_mem(session)
    stage_relationship_endpoint_memberships(
        session,
        project,
        active_revision_id=revision.id,
    )
    stage_relationship_branch_replacements(session, include_memberships=True)
    suppressed = 0
    while True:
        ids = list(
            session.execute(
                text(
                    f"""
            SELECT r.id FROM entity_relationships r
            LEFT JOIN tmp_relationship_audit_endpoint_memberships from_m
              ON from_m.member_entity_id = r.from_entity_id
            LEFT JOIN tmp_relationship_audit_endpoint_memberships to_m
              ON to_m.member_entity_id = r.to_entity_id
            LEFT JOIN tmp_relationship_audit_branch_replacements from_br
              ON from_br.source_entity_id = COALESCE(
                  from_m.canonical_entity_id, r.from_entity_id
              )
            LEFT JOIN tmp_relationship_audit_branch_replacements to_br
              ON to_br.source_entity_id = COALESCE(
                  to_m.canonical_entity_id, r.to_entity_id
              )
            WHERE r.project_id = :project_id
              AND r.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
              AND r.review_status = 'accepted'
              AND r.from_entity_id <> r.to_entity_id
              AND COALESCE(
                  from_br.visible_entity_id,
                  from_m.canonical_entity_id,
                  r.from_entity_id
              ) = COALESCE(
                  to_br.visible_entity_id,
                  to_m.canonical_entity_id,
                  r.to_entity_id
              )
              AND EXISTS (
                  SELECT 1
                  FROM tmp_relationship_audit_branch_replacements a
                  JOIN tmp_relationship_audit_branch_replacements b
                    ON a.visible_entity_id = b.visible_entity_id
                  WHERE a.source_entity_id = r.from_entity_id
                    AND b.source_entity_id = r.to_entity_id
              )
            ORDER BY r.id LIMIT 500
            """
                ),
                {
                    "project_id": project.id,
                    "tenant_id": project.tenant_id,
                    **branch_scope_sql_params(),
                },
            ).scalars()
        )
        if not ids:
            return suppressed
        rows = session.exec(
            select(EntityRelationship).where(
                col(EntityRelationship.id).in_(ids),
                EntityRelationship.project_id == project.id,
            )
        ).all()
        if len(rows) != len(ids):
            raise ValueError("relationship visibility changed during revision activation")
        working = ensure_working_copies(
            session,
            rows,
            resource_kind="relationship",
            display_name=lambda row: row.relationship_type,
        )
        for row in working:
            row.review_status = "suppressed"
            row.properties = {
                **dict(row.properties or {}),
                "identity_resolution_suppression": {
                    "reason": "canonical_branch_duplicate_self_loop",
                    "revision_id": str(revision.id),
                },
            }
            session.add(row)
        session.flush()
        suppressed += len(working)


RELATIONSHIP_SELF_LOOP_HOLDBACK_REASON = (
    "Merge retracted: it would collapse an accepted relationship into a "
    "self-loop (canonical_relationship_self_loop)."
)


@dataclass(frozen=True)
class SelfLoopMergeHoldback:
    """What a revision gave up to keep a contradicted merge out of the graph."""

    retracted_edges: int
    left_for_gate_edges: int
    memberships_reverted: int
    decisions_rejected: int

    def as_metadata(self) -> dict[str, Any]:
        return {
            "retracted_edges": self.retracted_edges,
            # Non-zero means the gate is about to fail and this is the
            # explanation the bare count never gave.
            "left_for_gate_edges": self.left_for_gate_edges,
            "memberships_reverted": self.memberships_reverted,
            "decisions_rejected": self.decisions_rejected,
        }


def hold_back_revision_self_loop_merges(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> SelfLoopMergeHoldback:
    """Drop the merges that would collapse a real relationship into a self-loop.

    A merge that makes ``X -> Y`` into ``C -> C`` is contradicted by its own
    evidence: the corpus asserts a relationship between two things the merge
    claims are one thing. ``specialization_of`` is the benign case and is
    suppressed before this runs; anything still looping here is a merge worth
    doubting.

    Doubting it is not a reason to discard the whole revision, which is what
    the activation gate alone does -- one contradicted pair out of hundreds of
    thousands takes every good merge in the run down with it, and reports a
    count rather than a culprit. So a contradicted merge is reverted on its own
    and its decision is rejected, which is what keeps the next pass from
    proposing it again and looping forever.

    What makes that safe is the narrow set it applies to: merges this revision
    would introduce that are not already live in the active revision. Declining
    to publish one retracts nothing an earlier run published, which is the line
    ``reject_decision`` draws when it refuses to reject an accepted decision.

    Membership lineage alone is not that line -- parent revisions copy their
    ``source_decision_id`` forward, so it reaches merges that are already
    published. Neither is the run id: a fixpoint convergence commits a run per
    pass, so pass 1's merges look like an earlier run's work to pass 5 when
    both are the same uncommitted compile. Presence in the active revision is
    the only test that separates published from pending.

    The gate still fires, unchanged, for every self-loop outside that set:

    - an edge that was already ``X -> X`` in the source data, which no merge
      caused and no revert can fix;
    - a merge already live in the active revision, which is settled history;
    - a merge an operator decided, because a human promise that two things are
      one thing is not something an activation pass may quietly overturn;
    - a membership with no decision behind it, which could be reverted but not
      durably rejected, so reverting it would spin forever instead.

    Those are reported as ``left_for_gate_edges`` so the failure that follows
    names its cause, which the bare ``canonical_self_loop_edges=N`` never did.

    Rejections are written as ``auto_applied``. A ``protected`` rejection whose
    disposition is anything else is this codebase's marker for an operator's
    promise, terminal across every future contract version; a machine claiming
    that would make the pair permanently unmergeable. ``auto_applied`` is
    terminal only under the policy that produced it, which stops the loop now
    and still lets a new contract reconsider the pair later.

    Must run before the read model is refreshed. Archival is derived from
    memberships, so reverting one here keeps the entity unarchived rather than
    trading a self-loop failure for an archived-endpoint failure.
    """

    project = session.get(Project, revision.project_id)
    if project is None:
        raise ValueError("project not found")
    # The read overlay makes Main's revisions visible from a branch, and these
    # are raw statements, so the ORM branch-write guard never sees them. Refuse
    # rather than let a branch retract Main's merges.
    if revision.project_branch_id != current_project_branch_id():
        raise ValueError("revision is outside the current branch scope")
    # The graph as published right now. Everything in it is settled; everything
    # this revision adds on top is still this compile's to withdraw.
    active_revision_id = session.execute(
        text(
            f"""
            SELECT id FROM entity_graph_revisions
            WHERE project_id = :project_id
              AND tenant_id IS NOT DISTINCT FROM :tenant_id
              AND status = 'active'
              AND {exact_branch_predicate_sql("entity_graph_revisions")}
            LIMIT 1
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            **branch_scope_sql_params(),
        },
    ).scalar()
    set_relationship_integrity_work_mem(session)
    stage_relationship_endpoint_memberships(
        session,
        project,
        active_revision_id=revision.id,
    )
    stage_relationship_branch_replacements(session, include_memberships=True)
    # The reverted CTE below deletes membership rows of this revision, so any
    # persisted effective set for it (a forced re-activation) is no longer the
    # walk's answer. Activation re-persists at the end of the read model.
    invalidate_effective_memberships(session, revision_ids=[revision.id])
    row = session.execute(
        text(
            """
            WITH looping_edges AS (
                SELECT r.id,
                       r.from_entity_id,
                       r.to_entity_id
                FROM entity_relationships r
                LEFT JOIN tmp_relationship_audit_endpoint_memberships from_m
                  ON from_m.member_entity_id = r.from_entity_id
                LEFT JOIN tmp_relationship_audit_endpoint_memberships to_m
                  ON to_m.member_entity_id = r.to_entity_id
                LEFT JOIN tmp_relationship_audit_branch_replacements from_br
                  ON from_br.source_entity_id = COALESCE(
                      from_m.canonical_entity_id, r.from_entity_id
                  )
                LEFT JOIN tmp_relationship_audit_branch_replacements to_br
                  ON to_br.source_entity_id = COALESCE(
                      to_m.canonical_entity_id, r.to_entity_id
                  )
                WHERE r.project_id = :project_id
                  AND ((:tenant_id IS NULL AND r.tenant_id IS NULL)
                       OR r.tenant_id = :tenant_id)
                  AND {relationship_branch_predicate}
                  AND r.review_status = 'accepted'
                  -- Only merge-induced loops. An edge that is already
                  -- X -> X is a source-data defect no merge caused and no
                  -- revert can fix, so it is left for the gate to reject.
                  AND r.from_entity_id <> r.to_entity_id
                  AND COALESCE(
                      from_br.visible_entity_id,
                      from_m.canonical_entity_id,
                      r.from_entity_id
                  ) = COALESCE(
                      to_br.visible_entity_id,
                      to_m.canonical_entity_id,
                      r.to_entity_id
                  )
            ),
            -- Both endpoints, not one: the contradiction says the two things
            -- are not the same, and nothing here says which side is wrong.
            contradicted_endpoints AS (
                SELECT from_entity_id AS entity_id FROM looping_edges
                UNION
                SELECT to_entity_id AS entity_id FROM looping_edges
            ),
            -- Retractable = this revision's own membership, in this exact
            -- scope, backed by an automated decision this pass may rewrite.
            -- Anything else is left for the gate rather than half-undone.
            retractable AS (
                SELECT membership.id AS membership_id,
                       membership.member_entity_id,
                       decision.id AS decision_id
                FROM entity_graph_revision_memberships membership
                JOIN contradicted_endpoints
                  ON contradicted_endpoints.entity_id = membership.member_entity_id
                JOIN entity_resolution_decisions decision
                  ON decision.id = membership.source_decision_id
                WHERE membership.revision_id = :revision_id
                  AND membership.project_id = :project_id
                  AND membership.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {membership_branch_predicate}
                  AND membership.canonical_entity_id IS NOT NULL
                  AND membership.canonical_entity_id != membership.member_entity_id
                  AND decision.project_id = :project_id
                  AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {decision_branch_predicate}
                  -- Settled history is what is already live in the active
                  -- revision. A merge absent from it has never been part of
                  -- the graph, so declining to introduce it retracts nothing
                  -- an earlier run published -- which is the line
                  -- reject_decision draws. Run id is the wrong test: a
                  -- fixpoint convergence commits a run per pass, so pass 1's
                  -- merges look "earlier" to pass 5 while both are this same
                  -- compile's uncommitted work.
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_graph_revision_memberships live
                      WHERE live.revision_id = :active_revision_id
                        AND live.member_entity_id = membership.member_entity_id
                        AND live.canonical_entity_id = membership.canonical_entity_id
                  )
                  -- An operator's promise, by this codebase's definition.
                  AND decision.decided_by IS NULL
                  AND NOT (
                      decision.protected
                      AND decision.resolution_disposition IS DISTINCT FROM 'auto_applied'
                  )
            ),
            reverted AS (
                DELETE FROM entity_graph_revision_memberships membership
                USING retractable
                WHERE membership.id = retractable.membership_id
                RETURNING membership.id
            ),
            rejected AS (
                UPDATE entity_resolution_decisions decision
                SET status = 'rejected',
                    protected = TRUE,
                    resolution_disposition = 'auto_applied',
                    -- The flywheel reads resolved_outcome; leaving it NULL
                    -- would make these rejections invisible to training.
                    resolved_outcome = :distinct_outcome,
                    decided_at = now(),
                    decision_note = COALESCE(decision.decision_note || E'\\n', '')
                        || :holdback_reason,
                    updated_at = now()
                FROM retractable
                WHERE decision.id = retractable.decision_id
                RETURNING decision.id
            ),
            retracted_edges AS (
                SELECT DISTINCT looping_edges.id
                FROM looping_edges
                JOIN retractable
                  ON retractable.member_entity_id IN (
                         looping_edges.from_entity_id,
                         looping_edges.to_entity_id
                     )
            )
            SELECT (SELECT count(*) FROM retracted_edges)::bigint AS retracted,
                   (SELECT count(*) FROM looping_edges)::bigint
                     - (SELECT count(*) FROM retracted_edges)::bigint AS left_for_gate,
                   (SELECT count(*) FROM reverted)::bigint AS memberships,
                   (SELECT count(*) FROM rejected)::bigint AS decisions
            """.format(
                relationship_branch_predicate=branch_resource_overlay_predicate_sql(
                    "r", resource_kind="relationship"
                ),
                membership_branch_predicate=exact_branch_predicate_sql("membership"),
                decision_branch_predicate=exact_branch_predicate_sql("decision"),
            )
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "revision_id": revision.id,
            "active_revision_id": active_revision_id,
            "distinct_outcome": DISTINCT_OUTCOME,
            "holdback_reason": RELATIONSHIP_SELF_LOOP_HOLDBACK_REASON,
            **branch_scope_sql_params(),
        },
    ).one()
    return SelfLoopMergeHoldback(
        retracted_edges=int(row.retracted or 0),
        left_for_gate_edges=int(row.left_for_gate or 0),
        memberships_reverted=int(row.memberships or 0),
        decisions_rejected=int(row.decisions or 0),
    )


__all__ = [
    "RELATIONSHIP_SELF_LOOP_HOLDBACK_REASON",
    "suppress_revision_branch_duplicate_self_loop_relationships",
    "SelfLoopMergeHoldback",
    "hold_back_revision_self_loop_merges",
    "relationship_integrity_row",
    "set_relationship_integrity_work_mem",
    "suppress_revision_specialization_self_loop_relationships",
]
