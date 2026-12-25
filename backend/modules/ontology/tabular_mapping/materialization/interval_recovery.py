"""Apply source-verified interval corrections with durable before-images."""

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlmodel import col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.project_branches.copy_on_write import ensure_working_copy

_BATCH = 100
_MAX_REPAIRS = 1_000


@dataclass(frozen=True)
class VerifiedIntervalRepair:
    """Verifier output pinned to one existing edge revision and its endpoints.

    This internal write-stage input must come from the immutable-source verifier,
    never directly from an HTTP request or an operator-supplied date patch.
    """

    relationship_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str
    expected_updated_at: datetime
    valid_from: datetime
    valid_to: datetime


def _restore_verified_plan(saved, proposed, fingerprint, transaction_id):
    """Recover the original verified work after a partial batch committed."""
    if (
        saved.get("mapping_fingerprint") != fingerprint
        or saved.get("source_transaction_id") != str(transaction_id)
        or not isinstance(saved.get("changes"), list)
        or len(saved["changes"]) > _MAX_REPAIRS
        or not isinstance(saved.get("backups"), dict)
    ):
        raise ValueError("Interval recovery checkpoint inputs changed")
    try:
        original = [
            VerifiedIntervalRepair(
                **{
                    key: uuid.UUID(value)
                    if key.endswith("_id")
                    else datetime.fromisoformat(value)
                    if key in {"expected_updated_at", "valid_from", "valid_to"}
                    else value
                    for key, value in item.items()
                }
            )
            for item in saved["changes"]
        ]
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid persisted interval recovery plan") from exc
    remaining = [c for c in original if str(c.relationship_id) not in saved["backups"]]
    if _json_hash([asdict(c) for c in original]) != saved.get("fingerprint") or proposed not in (
        original,
        remaining,
    ):
        raise ValueError("Interval recovery plan changed after checkpointing")
    return original


def _snapshot(edge):
    return {
        "valid_from": _as_utc(edge.valid_from).isoformat() if edge.valid_from else None,
        "valid_to": _as_utc(edge.valid_to).isoformat() if edge.valid_to else None,
        "updated_at": _as_utc(edge.updated_at).isoformat(),
    }


def _require_inputs(session, run, mapping, table, fingerprint):
    session.refresh(mapping, with_for_update=True)
    session.refresh(table, with_for_update=True)
    if not is_owned_by(mapping, current_project_branch_id(), session=session):
        raise ValueError("Recovery execution branch does not own the mapping")
    if (
        (run.mapping_id, run.datatable_id, run.project_id, run.tenant_id, run.project_branch_id)
        != (mapping.id, table.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        or mapping.datatable_id != table.id
        or mapping.status != "active"
        or (table.project_id, table.tenant_id) != (mapping.project_id, mapping.tenant_id)
        or table.archived_at is not None
        or run.source_transaction_id is None
        or run.source_transaction_id != table.live_transaction_id
        or run.schema_fingerprint != mapping.schema_fingerprint
        or mapping_content_fingerprint(mapping) != fingerprint
    ):
        raise ValueError("Recovery inputs changed; committed repairs remain recorded")


def apply_verified_interval_repairs(
    session,
    *,
    run,
    mapping,
    table,
    changes,
    mapping_fingerprint,
    phase_checkpoint,
    progress_callback=None,
):
    """Apply bounded widening corrections; never certify a materialization baseline.

    Each checkpoint commits the edge changes together with their before-images.
    A retry checks the exact resulting revision before skipping committed work.
    Caller owns source verification and the worker's lease/transaction fence.
    """
    if phase_checkpoint is None or run.lease_token is None:
        raise ValueError("Interval recovery requires a leased, cancellable worker")
    if not isinstance((run.execution_options or {}).get(BOUNDED_RECOVERY_OPTION), dict):
        raise ValueError("Interval recovery requires a persisted bounded-recovery plan")
    if len(changes) > _MAX_REPAIRS or len({c.relationship_id for c in changes}) != len(changes):
        raise ValueError("Interval recovery plan exceeds its bound or repeats an edge")
    for change in changes:
        if (
            any(
                value.tzinfo is None
                for value in (change.expected_updated_at, change.valid_from, change.valid_to)
            )
            or change.valid_from > change.valid_to
        ):
            raise ValueError("Verified intervals require ordered, timezone-aware bounds")
    ordered = sorted(changes, key=lambda change: change.relationship_id)
    digest = _json_hash([asdict(change) for change in ordered])
    plan = dict(run.execution_options[BOUNDED_RECOVERY_OPTION])
    if plan.get("version") != 1:
        raise ValueError("Unsupported bounded-recovery plan version")
    saved = plan.get("interval_repair")
    if saved is not None:
        ordered = _restore_verified_plan(
            saved, ordered, mapping_fingerprint, run.source_transaction_id
        )
        digest = saved["fingerprint"]
    else:
        saved = {
            "fingerprint": digest,
            "mapping_fingerprint": mapping_fingerprint,
            "source_transaction_id": str(run.source_transaction_id),
            "changes": json.loads(json.dumps([asdict(c) for c in ordered], default=str)),
            "backups": {},
        }
    if saved.get("fingerprint") != digest or not isinstance(saved.get("backups"), dict):
        raise ValueError("Interval recovery plan changed after checkpointing")
    backups = dict(saved["backups"])
    if set(backups) - {str(change.relationship_id) for change in ordered}:
        raise ValueError("Interval recovery contains unrelated checkpoint entries")
    if not ordered:
        phase_checkpoint()
        _require_inputs(session, run, mapping, table, mapping_fingerprint)
        phase_checkpoint()
        return 0
    processed = 0
    for start in range(0, len(ordered), _BATCH):
        phase_checkpoint()
        _require_inputs(session, run, mapping, table, mapping_fingerprint)
        for change in ordered[start : start + _BATCH]:
            edge = session.exec(
                select(EntityRelationship)
                .where(
                    EntityRelationship.id == change.relationship_id,
                    EntityRelationship.project_id == mapping.project_id,
                    col(EntityRelationship.tenant_id).is_not_distinct_from(mapping.tenant_id),
                    owned_by_clause(EntityRelationship, mapping.project_branch_id),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            ).one_or_none()
            if edge is None or (
                edge.from_entity_id,
                edge.to_entity_id,
                edge.relationship_type,
                (edge.properties or {}).get("_tabular", {}).get("mapping_id"),
            ) != (
                change.from_entity_id,
                change.to_entity_id,
                change.relationship_type,
                str(mapping.id),
            ):
                raise ValueError("Relationship ownership or endpoints changed during recovery")
            key = str(edge.id)
            if key in backups:
                if _snapshot(edge) != backups[key]["after"]:
                    raise ValueError("A repaired relationship changed after its checkpoint")
                processed += 1
                continue
            if _as_utc(edge.updated_at) != _as_utc(change.expected_updated_at):
                raise ValueError("Relationship revision changed since source verification")
            if (
                edge.valid_from is None
                or edge.valid_to is None
                or change.valid_from > _as_utc(edge.valid_from)
                or change.valid_to < _as_utc(edge.valid_to)
                or (change.valid_from, change.valid_to)
                == (_as_utc(edge.valid_from), _as_utc(edge.valid_to))
            ):
                raise ValueError("Interval recovery only restores proven missing date ranges")
            # The owned-only query and execution-scope fence make this a no-op;
            # inherited Main rows must never be repaired from a child branch.
            edge = ensure_working_copy(
                session, edge, resource_kind="relationship", display_name=edge.relationship_type
            )
            before = _snapshot(edge)
            edge.valid_from, edge.valid_to = change.valid_from, change.valid_to
            edge.updated_at = utcnow()
            session.add(edge)
            backups[key] = {"before": before, "after": _snapshot(edge)}
            processed += 1
        run.execution_options = {
            **run.execution_options,
            BOUNDED_RECOVERY_OPTION: {
                **plan,
                "interval_repair": {**saved, "backups": dict(backups)},
            },
        }
        session.add(run)
        if progress_callback is not None:
            progress_callback("restoring_relationship_dates", processed, len(ordered))
    phase_checkpoint()
    return processed
