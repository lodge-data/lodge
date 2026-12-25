"""Activation-lifecycle preflight checks for entity graph revisions."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision as _active_entity_graph_revision,
)
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_pointer,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_evidence import (
    evidence_decision_scope,
    stale_hard_identifier_decision_count,
)
from backend.modules.ontology.identity_resolution.revisions.revision_memberships import (
    current_effective_revision_membership_count,
)
from backend.modules.ontology.identity_resolution.types import StaleRevisionEvidenceError

# Manifest key naming the decisions whose hard-identifier evidence a revision
# must verify. A repair replays merges its source graph already holds; their
# evidence was checked when they were first compiled, and a claim that later
# moved to a newer survivor is not revoked evidence. Absent, every source
# decision is checked.
EVIDENCE_DECISION_IDS_METADATA_KEY = "evidence_decision_ids"


def active_entity_graph_revision_needs_refresh(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> bool:
    revision = _active_entity_graph_revision(session, project_id=project_id)
    if revision is None or revision.tenant_id != tenant_id:
        return False
    stored_count = (revision.metadata_json or {}).get("membership_count")
    if stored_count is None:
        return False
    return int(stored_count) != current_effective_revision_membership_count(
        session,
        revision=revision,
    )


def activation_is_noop(
    session: Session,
    *,
    revision: EntityGraphRevision,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Re-activating the already-active revision skips the expensive refresh.

    A stale active revision (its stored membership count no longer matches the
    effective graph) still runs the full activation as the repair path.
    """

    if revision.status != GRAPH_REVISION_ACTIVE:
        return False
    pointer = active_entity_graph_revision_pointer(session, project_id=revision.project_id)
    if pointer != revision.id:
        return False
    return not active_entity_graph_revision_needs_refresh(
        session,
        tenant_id=tenant_id,
        project_id=revision.project_id,
    )


def assert_revision_evidence_fresh(
    session: Session,
    *,
    revision: EntityGraphRevision,
    tenant_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID],
) -> None:
    """Block activation when the revision's hard-identifier evidence is revoked.

    Compile already rejects stale decisions, but claims can be revoked between
    compile and activation, and rollback can target arbitrarily old revisions.
    """

    manifest = dict(revision.metadata_json or {})
    raw_decision_id = manifest.get("source_decision_id")
    try:
        manifest_decision_id = uuid.UUID(str(raw_decision_id)) if raw_decision_id else None
    except (TypeError, ValueError):
        manifest_decision_id = None
    source_decision_id, source_decision_ids = evidence_decision_scope(
        source_decision_id=manifest_decision_id,
        source_decision_ids=revision_manifest_source_decision_ids(revision),
        evidence_decision_ids=(
            _manifest_uuids(revision, EVIDENCE_DECISION_IDS_METADATA_KEY)
            if EVIDENCE_DECISION_IDS_METADATA_KEY in manifest
            else None
        ),
    )
    if not source_run_ids and source_decision_id is None and not source_decision_ids:
        return
    stale_count = stale_hard_identifier_decision_count(
        session,
        tenant_id=tenant_id,
        project_id=revision.project_id,
        source_run_ids=source_run_ids,
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
    )
    if stale_count:
        raise StaleRevisionEvidenceError(
            f"entity graph revision cannot activate: {stale_count} accepted "
            "decision(s) reference revoked hard-identifier evidence"
        )
    # No missing-endpoint activation gate (see create_entity_graph_revision):
    # dangling winners are impossible under the SET NULL FKs and a deleted
    # retired row is the expected result of the accepted merge.


def revision_manifest_source_run_ids(revision: EntityGraphRevision) -> list[uuid.UUID]:
    return _manifest_uuids(revision, "source_run_ids")


def revision_manifest_source_decision_ids(revision: EntityGraphRevision) -> list[uuid.UUID]:
    return _manifest_uuids(revision, "source_decision_ids")


def _manifest_uuids(revision: EntityGraphRevision, key: str) -> list[uuid.UUID]:
    manifest = dict(revision.metadata_json or {})
    values: list[uuid.UUID] = []
    for value in manifest.get(key) or []:
        try:
            values.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    return values


__all__ = [
    "EVIDENCE_DECISION_IDS_METADATA_KEY",
    "activation_is_noop",
    "active_entity_graph_revision_needs_refresh",
    "assert_revision_evidence_fresh",
    "revision_manifest_source_decision_ids",
    "revision_manifest_source_run_ids",
]
