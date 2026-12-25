"""Worker steps that apply, withdraw and preview one saved rule."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification import (
    classify_batch,
    clear_pending,
    rule_targets,
    withdraw_rule,
)
from backend.modules.permissions.data_access.governance_records import (
    claim_requirements,
    principals_for,
)
from backend.modules.permissions.data_access.grants import enabled_grant_rules, refresh_principal
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.record_source import (
    record_pages,
    selected_record_ids,
)
from backend.modules.permissions.data_access.rule_contributions import set_source_contributions
from backend.modules.permissions.data_access.rule_store import StoredRule, get_rule
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule
from backend.modules.permissions.data_access.work import WorkItem

PAGE = 500
# Records a rule apply classifies or withdraws per transaction. Each one holds
# the project's access lock (1963), which table reads and input approvals wait
# for, and renews the job's lease only when it commits. A page that
# takes longer than the 5 minute lease is reclaimed and restarted from its
# first record, again and again, while holding the lock.
APPLY_PAGE = 100
PRINCIPAL_COMMIT = 25


@dataclass(frozen=True)
class Progress:
    """Called after each durable step; returns False when the job was cancelled."""

    report: Callable[[int], bool]
    commit: Callable[[], None]
    fence: Callable[[], bool] | None = None
    initiator_id: uuid.UUID | None = None
    # Records a resume position with the progress, for jobs that can continue
    # where they stopped. Without it, `step_at` records progress only.
    report_position: Callable[[int, str], bool] | None = None

    def step(self, processed: int) -> bool:
        """Record progress and commit it with the finished step.

        The progress write locks the job's row. Committing it at once keeps
        that lock from being held while the next step waits for the project's
        access lock, which other access writers take before the job row.
        """
        running = self.report(processed)
        self.commit()
        return running

    def step_at(self, processed: int, position: str) -> bool:
        """`step`, also committing where the job resumes if its transaction is lost."""
        if self.report_position is None:
            return self.step(processed)
        running = self.report_position(processed, position)
        self.commit()
        return running


class AwaitingInputApproval(Exception):
    """A widening version waits for its own input approval instead of holding records."""


def _awaits_input_approval(session: Session, stored: StoredRule) -> bool:
    """Whether a widening version's input approval is still running.

    While `pending_widens` is set, every record keeps its current, stricter
    requirement, so waiting costs nobody access. Applying first would hold
    every record whose inputs are not yet approved. A failed or revoked
    approval no longer blocks: the apply proceeds and holds what it must.
    """
    from backend.modules.permissions.data_access.input_approvals import input_review_required

    if not input_review_required(stored.rule):
        return False
    return bool(
        session.execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM access_rules r "
                "JOIN access_input_approvals a ON a.rule_id=r.id AND a.rule_version=r.version "
                "AND a.completed_at IS NULL AND a.revoked_at IS NULL "
                "JOIN access_work w ON w.project_id=r.project_id AND w.kind='input_approve' "
                "AND w.payload->>'approval_id'=a.id::text AND w.status IN ('queued','running') "
                "WHERE r.id=:rule AND r.version=:version AND r.pending_widens)"
            ),
            {"rule": stored.id, "version": stored.version},
        ).scalar_one()
    )


def apply_rule(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    assert item.project_id is not None and item.rule_id is not None
    stored = get_rule(session, item.project_id, item.rule_id)
    if not stored.enabled:
        return remove_rule(session, item, progress)
    if _awaits_input_approval(session, stored):
        raise AwaitingInputApproval
    if isinstance(stored.rule, ClassificationRule):
        result = _apply_classification(session, item.project_id, stored, progress)
    else:
        result = _apply_grants(session, item.project_id, stored, progress)
    if not result.get("cancelled"):
        session.execute(
            text(
                "UPDATE access_rules SET applied_version = :version WHERE id = :rule "
                "AND version = :version"
            ),
            {"version": stored.version, "rule": stored.id},
        )
    return result


def _rule_is_current(session: Session, project_id: uuid.UUID, stored: StoredRule) -> bool:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    # Not the key: a save's evidence refers to the rule it was checked against.
    row = session.execute(
        text("SELECT version, enabled FROM access_rules WHERE id = :rule FOR NO KEY UPDATE NOWAIT"),
        {"rule": stored.id},
    ).one_or_none()
    return row is not None and row.version == stored.version and row.enabled


def _apply_classification(
    session: Session, project_id: uuid.UUID, stored: StoredRule, progress: Progress
) -> dict[str, Any]:
    rule = stored.rule
    assert isinstance(rule, ClassificationRule)
    if not _rule_is_current(session, project_id, stored):
        return {"cancelled": True, "scanned": 0, "matched": 0}
    from backend.modules.permissions.data_access.table_row_access import (
        apply_table_row_rule,
        withdraw_table_row_rule,
    )

    if rule.target == "table_rows":
        return apply_table_row_rule(session, project_id, stored, progress)
    previous_rows = withdraw_table_row_rule(session, project_id, stored.id, progress)
    if previous_rows.get("cancelled"):
        return previous_rows
    if not rule.properties:
        from backend.modules.permissions.data_access.property_values import withdraw_rule_properties

        withdraw_rule_properties(session, project_id, stored.id)
    previous = rule_targets(session, project_id, stored.id)
    seen: set[tuple[str, uuid.UUID]] = set()
    resolver = KeyResolver(session, project_id)
    processed = matched = 0
    selected_ids = selected_record_ids(rule.selector.conditions)
    for kind in sorted(rule.selector.asset_kinds):
        if not _rule_is_current(session, project_id, stored):
            return {"cancelled": True, "scanned": processed, "matched": matched}
        for page in record_pages(
            session,
            project_id,
            kind,
            limit=APPLY_PAGE,
            # Previous effects must also be withdrawn if their type no
            # longer matches. Evaluation still checks the complete selector.
            entity_types=rule.selector.entity_types if selected_ids is None else (),
            for_update=True,
            include_archived=True,
            include_branches=True,
            selected_ids=selected_ids,
            previous_rule=stored.id,
        ):
            claim_requirements(session, kind, page)
            counts = classify_batch(
                session, project_id, kind, page, [stored], resolver, release_pending=False
            )
            matched += len(counts)
            seen.update(
                (kind.value, uuid.UUID(str(record.get("_access_logical_id", record["id"]))))
                for record in page
            )
            processed += len(page)
            if not progress.step(processed):
                return {"cancelled": True, "scanned": processed, "matched": matched}
            if not _rule_is_current(session, project_id, stored):
                return {"cancelled": True, "scanned": processed, "matched": matched}
    stale = sorted(previous - seen, key=str)
    for start in range(0, len(stale), APPLY_PAGE):
        if not _rule_is_current(session, project_id, stored):
            return {"cancelled": True, "scanned": processed, "matched": matched}
        from backend.modules.permissions.data_access.operation_requirements import (
            set_rule_operations,
        )
        from backend.modules.permissions.data_access.property_values import set_rule_properties
        from backend.modules.permissions.data_access.tuples import AccessRequirements

        chunk = stale[start : start + APPLY_PAGE]
        for kind_name, identifier in chunk:
            session.execute(
                text(
                    "DELETE FROM lodge_private.classification_instance_effects WHERE project_id=:p "
                    "AND target_kind=:kind AND logical_asset_id=:id AND rule_id=:r"
                ),
                {"p": project_id, "kind": kind_name, "id": identifier, "r": stored.id},
            )
            set_rule_properties(session, project_id, _kind(kind_name), identifier, stored.id, {})
            set_rule_operations(
                session,
                project_id,
                _kind(kind_name),
                identifier,
                stored.id,
                frozenset(),
                AccessRequirements(),
                {},
            )
            clear_pending(session, project_id, _kind(kind_name), [identifier], rule_id=stored.id)
            session.execute(
                text(
                    "DELETE FROM lodge_private.access_record_holds WHERE project_id=:p "
                    "AND source_kind='rule' AND target_kind=:kind AND target_id=:id AND rule_id=:r"
                ),
                {"p": project_id, "kind": kind_name, "id": identifier, "r": stored.id},
            )
        set_source_contributions(
            session,
            project_id,
            source_kind="rule",
            source_id=stored.id,
            contributions=[(_kind(kind), identifier, None) for kind, identifier in chunk],
        )
        if not progress.step(processed):
            return {"cancelled": True, "scanned": processed, "matched": matched}
    return {"scanned": processed, "matched": matched, "withdrawn": len(stale)}


def _kind(value: str) -> AssetKind:
    return AssetKind(value)


def _apply_grants(
    session: Session, project_id: uuid.UUID, stored: StoredRule, progress: Progress
) -> dict[str, Any]:
    rules = enabled_grant_rules(session, project_id)
    targets = principals_for(session, project_id, rules)
    resolver = KeyResolver(session, project_id)
    changed = 0
    for index, (kind, principal_id) in enumerate(targets, start=1):
        if not _rule_is_current(session, project_id, stored):
            return {"cancelled": True, "people": index - 1, "changed": changed}
        rules = enabled_grant_rules(session, project_id)
        change = refresh_principal(session, project_id, kind, principal_id, rules, resolver)
        changed += 0 if change.empty else 1
        if index % PRINCIPAL_COMMIT == 0 and not progress.step(index):
            return {"cancelled": True, "people": index, "changed": changed}
    return {"people": len(targets), "changed": changed}


def remove_rule(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    """Withdraw a deleted or disabled rule's effect from records and people."""
    assert item.project_id is not None and item.rule_id is not None
    if item.payload.get("rule_kind") == "grant":
        removed = session.execute(
            text(
                "DELETE FROM access_principal_grants WHERE project_id = :project "
                "AND source_id = :rule RETURNING id"
            ),
            {"project": item.project_id, "rule": item.rule_id},
        ).all()
        return {"grants_removed": len(removed)}
    from backend.modules.permissions.data_access.table_row_access import withdraw_table_row_rule

    rows = withdraw_table_row_rule(session, item.project_id, item.rule_id, progress)
    if rows.get("cancelled"):
        return rows
    return {
        "records_recomputed": withdraw_rule(session, item.project_id, item.rule_id),
        "table_rows_recomputed": rows["scanned"],
    }


__all__ = ["Progress", "apply_rule", "remove_rule", "GrantRule"]
