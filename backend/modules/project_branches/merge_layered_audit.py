"""The flip's per-change audit rows, written set-based.

Every graph edit and deletion gets a ``branch_merge`` provenance operation
and every per-change entry an ``asset.branch_merged`` event. Written one by one
(``bind_branch_merge_change_provenance``, ``emit_main_merge_event``) each is an
ORM insert and a flush; a large branch's edits made that three round
trips each inside the flip. These write the same rows in one statement each.
``test_layered_merge_audit.py`` pins that the rows are equal to the per-change
functions'. Branch-created graph rows get one manifest operation
(``record_manifest_operation``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, TEXT, UUID
from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import main_branch_scope_for_promotion
from backend.models.assets.provenance_operations import (
    ORIGIN_DETERMINISTIC_SYSTEM,
    ProvenanceOperation,
)
from backend.models.base import new_uuid, utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist_many
from backend.modules.project_branches.branch_runs import requested_via_audit
from backend.modules.project_branches.merge_entries import BranchCommitEntryView
from backend.modules.provenance.mutation_gateway import bind_provenance_operation_context


def record_manifest_operation(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    entity_count: int,
    relationship_count: int,
) -> None:
    """One ``branch_merge`` operation for every branch-created entity and relationship.

    Those rows become Main by membership, so they get no per-row operation;
    the commit's entries are the manifest.
    """

    operation = ProvenanceOperation(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        asset_kind="project_branch",
        asset_id=branch.id,
        operation_type="branch_merge",
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter_kind="system",
        actor_user_id=run.requested_by,
        run_id=run.id,
        source_refs=[{"kind": "project_branch", "id": str(branch.id), "commit_id": str(commit.id)}],
        metadata_json={
            "branch_name": branch.name,
            "branch_commit_id": str(commit.id),
            "manifest_table": "project_branch_commit_entries",
            "entity_count": entity_count,
            "relationship_count": relationship_count,
            "full_trace_retained": True,
            **requested_via_audit(run),
        },
        project_branch_id=None,
    )
    session.add(operation)
    session.flush()
    bind_provenance_operation_context(session, operation.id)


def bind_change_provenance_many(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    changes: Sequence[BranchCommitEntryView],
) -> set[tuple[str, uuid.UUID]]:
    """One ``branch_merge`` operation per change, as ``bind_branch_merge_change_provenance``.

    The transaction stays bound to the last change's operation, exactly as
    after the per-change loop. Returns the (kind, Main id) targets covered.
    """

    if not changes:
        return set()
    ids = [new_uuid() for _ in changes]
    now = utcnow()
    tenant_id = branch.tenant_id if branch.tenant_id is not None else get_tenant_id()
    session.execute(
        text(
            "INSERT INTO asset_provenance_operations (id, created_at, updated_at, tenant_id, "
            "project_id, project_branch_id, asset_kind, asset_id, operation_type, "
            "origin_class, emitter_kind, actor_user_id, model_id, conversation_id, "
            "tool_name, run_id, source_refs, metadata_json) "
            "SELECT op.id, :now, :now, :tenant, :project, NULL, op.kind, op.asset_id, "
            "'branch_merge', :origin, 'system', :actor, NULL, NULL, NULL, :run, "
            "CAST(:source_refs AS jsonb), CAST(:metadata AS jsonb) "
            "FROM unnest(:ids, :kinds, :assets) WITH ORDINALITY AS op(id, kind, asset_id, ord) "
            "ORDER BY op.ord"
        ).bindparams(
            bindparam("ids", type_=ARRAY(UUID(as_uuid=True))),
            bindparam("kinds", type_=ARRAY(TEXT)),
            bindparam("assets", type_=ARRAY(UUID(as_uuid=True))),
        ),
        {
            "now": now,
            "tenant": tenant_id,
            "project": branch.project_id,
            "origin": ORIGIN_DETERMINISTIC_SYSTEM,
            "actor": run.requested_by,
            "run": run.id,
            "source_refs": json.dumps(
                [{"kind": "project_branch", "id": str(branch.id), "commit_id": str(commit.id)}]
            ),
            "metadata": json.dumps(
                {
                    "branch_name": branch.name,
                    "branch_branch_id": str(branch.id),
                    "branch_commit_id": str(commit.id),
                    "full_trace_retained": True,
                    **requested_via_audit(run),
                }
            ),
            "ids": ids,
            "kinds": [change.resource_kind for change in changes],
            "assets": [change.logical_resource_id for change in changes],
        },
    )
    bind_provenance_operation_context(session, ids[-1])
    return {(change.resource_kind, change.logical_resource_id) for change in changes}


def emit_merge_events_many(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    changes: Sequence[BranchCommitEntryView],
) -> int:
    """``asset.branch_merged`` for each change of an asset kind, as ``emit_main_merge_event``."""

    events: list[DomainEvent] = []
    with main_branch_scope_for_promotion(session):
        for change in changes:
            try:
                kind = AssetKind(change.resource_kind)
            except ValueError:
                continue
            events.append(
                build_domain_event(
                    "asset.branch_merged",
                    actor_id=run.requested_by,
                    asset_kind=kind.value,
                    asset_id=change.logical_resource_id,
                    project_id=branch.project_id,
                    tenant_id=branch.tenant_id,
                    payload={
                        "branch_id": str(branch.id),
                        "branch_commit_id": str(commit.id),
                        **requested_via_audit(run),
                    },
                )
            )
        publish_and_persist_many(session, events)
    return len(events)


__all__ = [
    "bind_change_provenance_many",
    "emit_merge_events_many",
    "record_manifest_operation",
]
