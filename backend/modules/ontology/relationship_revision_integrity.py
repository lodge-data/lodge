"""Revision-time relationship integrity gates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import row_dict
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    ReadModelStaging,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.modules.ontology.relationship_foreign_integrity import FOREIGN_LINK_COUNT_KEYS
from backend.modules.ontology.relationship_integrity import (
    hold_back_revision_self_loop_merges,
    relationship_integrity_row,
    set_relationship_integrity_work_mem,
    suppress_revision_branch_duplicate_self_loop_relationships,
    suppress_revision_specialization_self_loop_relationships,
)
from backend.modules.ontology.relationship_integrity_read import (
    staged_archived_endpoint_relationships,
)

RELATIONSHIP_REVISION_INTEGRITY_ERROR_KEYS: tuple[str, ...] = (
    "missing_endpoint_edges",
    "cross_scope_endpoint_edges",
    "archived_endpoint_edges",
    "undefined_relationship_type_edges",
    "endpoint_type_mismatch_edges",
    "canonical_self_loop_edges",
)
RELATIONSHIP_REVISION_INTEGRITY_OBSERVATION_KEYS: tuple[str, ...] = (
    "duplicate_canonical_relationship_groups",
    "duplicate_canonical_relationship_edges",
    *FOREIGN_LINK_COUNT_KEYS,
)


@dataclass(frozen=True)
class RelationshipRevisionIntegrityCheck:
    counts: dict[str, int]

    @property
    def failed_counts(self) -> dict[str, int]:
        return {
            key: value
            for key in RELATIONSHIP_REVISION_INTEGRITY_ERROR_KEYS
            if (value := self.counts.get(key, 0)) > 0
        }

    @property
    def passed(self) -> bool:
        return not self.failed_counts

    def as_metadata(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "counts": dict(self.counts),
        }


def relationship_revision_integrity_for_revision(
    session: Session,
    *,
    revision: EntityGraphRevision,
    projected_read_model: ReadModelStaging | None = None,
) -> RelationshipRevisionIntegrityCheck:
    project = session.get(Project, revision.project_id)
    if project is None:
        raise IdentityResolutionError("project not found")
    set_relationship_integrity_work_mem(session)
    payload = row_dict(
        relationship_integrity_row(
            session,
            project,
            active_revision_id=revision.id,
            memberships_staged=True,
            projected_read_model=projected_read_model,
        )
    )
    return RelationshipRevisionIntegrityCheck(
        counts={
            key: int(payload.get(key) or 0)
            for key in (
                *RELATIONSHIP_REVISION_INTEGRITY_ERROR_KEYS,
                *RELATIONSHIP_REVISION_INTEGRITY_OBSERVATION_KEYS,
            )
        }
    )


def assert_relationship_revision_integrity(
    session: Session,
    *,
    revision: EntityGraphRevision,
    projected_read_model: ReadModelStaging | None = None,
) -> RelationshipRevisionIntegrityCheck:
    check = relationship_revision_integrity_for_revision(
        session, revision=revision, projected_read_model=projected_read_model
    )
    if not check.passed:
        failures = ", ".join(f"{key}={value}" for key, value in check.failed_counts.items())
        raise IdentityResolutionError(
            "entity graph revision cannot activate with invalid canonical relationships: "
            f"{failures}{_archived_endpoint_detail(session, revision=revision, check=check)}"
        )
    return check


_ARCHIVED_ENDPOINT_SAMPLE_LIMIT = 5


def _archived_endpoint_detail(
    session: Session,
    *,
    revision: EntityGraphRevision,
    check: RelationshipRevisionIntegrityCheck,
) -> str:
    """Name the relationships behind an archived-endpoint refusal.

    A bare count says the revision is wrong but not where; each sample shows
    the stored endpoints and the canonical entities they resolve to.
    """
    if not check.failed_counts.get("archived_endpoint_edges"):
        return ""
    project = session.get(Project, revision.project_id)
    if project is None:
        return ""
    samples = staged_archived_endpoint_relationships(
        session,
        project,
        active_revision_id=revision.id,
        limit=_ARCHIVED_ENDPOINT_SAMPLE_LIMIT,
    )
    described = "; ".join(
        f"{row['relationship_type']} {row['relationship_id']}: "
        f"{row['from_entity_id']}->{row['canonical_from_entity_id']}"
        f"{' (archived)' if row['canonical_from_archived'] else ''} to "
        f"{row['to_entity_id']}->{row['canonical_to_entity_id']}"
        f"{' (archived)' if row['canonical_to_archived'] else ''}"
        for row in samples
    )
    return f" [archived endpoints: {described}]" if described else ""


__all__ = [
    "RELATIONSHIP_REVISION_INTEGRITY_ERROR_KEYS",
    "RelationshipRevisionIntegrityCheck",
    "assert_relationship_revision_integrity",
    "hold_back_revision_self_loop_merges",
    "relationship_revision_integrity_for_revision",
    "suppress_revision_branch_duplicate_self_loop_relationships",
    "suppress_revision_specialization_self_loop_relationships",
]
