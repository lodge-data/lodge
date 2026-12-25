"""Record and read the revision history of operation type policies.

An operation type is edited in place, so the row alone cannot say which rule
an earlier proposal, approval or execution ran under. Every change to the
policy-relevant definition appends a revision, and every run records the
revision it was proposed under and the one it executed under.
"""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.ontology_operation_type_revisions import (
    DEFINITION_SHA256_SQL,
    OntologyOperationTypeRevision,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations.errors import OperationValidationError

#: The columns that decide what an operation does and who may decide it. The
#: display name and description are labels and do not start a revision.
POLICY_FIELDS = (
    "name",
    "target_entity_type",
    "allowed_source_states",
    "resulting_state",
    "approval_policy",
    "parameter_schema",
    "effect_schema",
    "execution_adapter",
    "adapter_config",
    "side_effect_kind",
    "status",
)

_SHA256_OF_PARAMETER = text(
    "SELECT " + DEFINITION_SHA256_SQL.format(definition="CAST(:definition AS jsonb)")
)
#: The newest revision of one type and whether it describes ``:definition``.
#: Unscoped like ``latest_operation_type_revision``, for the same reason.
_LATEST_REVISION_MATCHING = text(
    "SELECT revision.id, revision.definition_sha256 = "
    + DEFINITION_SHA256_SQL.format(definition="CAST(:definition AS jsonb)")
    + " AS describes_definition FROM ontology_operation_type_revisions AS revision "
    "WHERE revision.operation_type_id = :operation_type_id "
    "ORDER BY revision.revision DESC LIMIT 1"
)


def operation_type_definition(
    operation_type: OntologyOperationTypeDefinition,
) -> dict[str, Any]:
    """The policy-relevant definition a revision captures, sharing the row's values."""

    return {field: getattr(operation_type, field) for field in POLICY_FIELDS}


def definition_sha256(session: Session, definition: dict[str, Any]) -> str:
    """SHA-256 of ``definition`` as the canonical ``jsonb`` text a revision stores."""

    return str(
        session.execute(_SHA256_OF_PARAMETER, {"definition": json.dumps(definition)}).scalar_one()
    )


def latest_operation_type_revision(
    session: Session,
    operation_type_id: uuid.UUID,
) -> OntologyOperationTypeRevision | None:
    """The newest revision of one operation type.

    Read across branch labels: a revision always carries its operation type's
    own label, so the unscoped read returns exactly that type's history, and
    revision numbers must be drawn from all of it to stay unique per type.
    """

    return session.exec(
        select(OntologyOperationTypeRevision)
        .where(OntologyOperationTypeRevision.operation_type_id == operation_type_id)
        .order_by(col(OntologyOperationTypeRevision.revision).desc())
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).first()


def list_operation_type_revisions(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
) -> list[OntologyOperationTypeRevision]:
    """Every revision of a visible operation type, newest first."""

    return list(
        session.exec(
            select(OntologyOperationTypeRevision)
            .where(OntologyOperationTypeRevision.operation_type_id == operation_type.id)
            .where(OntologyOperationTypeRevision.project_id == operation_type.project_id)
            .where(OntologyOperationTypeRevision.tenant_id == operation_type.tenant_id)
            .order_by(col(OntologyOperationTypeRevision.revision).desc())
        ).all()
    )


def record_operation_type_revision(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
    *,
    actor_id: uuid.UUID | None,
) -> OntologyOperationTypeRevision:
    """Return the revision describing the type's current definition.

    Appends revision N+1 when the definition differs from the newest revision
    (revision 1 for a type with none), and writes nothing when it is unchanged,
    so a no-op edit leaves the history alone. Called from the type's own
    checkout, after the edit; the type row is locked so two concurrent edits
    cannot draw the same revision number.
    """

    session.flush()
    # Locks the row the caller holds, whatever branch is checked out: a merge
    # records Main's revision from inside the branch, where Main's row is
    # replaced by the working copy and a scoped read would not find it.
    session.exec(
        select(OntologyOperationTypeDefinition.id)
        .where(OntologyOperationTypeDefinition.id == operation_type.id)
        .with_for_update()
        .execution_options(include_all_project_branches=True)
    ).one()
    definition = operation_type_definition(operation_type)
    sha256 = definition_sha256(session, definition)
    latest = latest_operation_type_revision(session, operation_type.id)
    if latest is not None and latest.definition_sha256 == sha256:
        return latest
    revision = OntologyOperationTypeRevision(
        tenant_id=operation_type.tenant_id,
        project_id=operation_type.project_id,
        project_branch_id=operation_type.project_branch_id,
        operation_type_id=operation_type.id,
        revision=1 if latest is None else latest.revision + 1,
        # A copy: the row's JSON values stay mutable after this revision.
        definition=copy.deepcopy(definition),
        definition_sha256=sha256,
        created_by=actor_id,
    )
    session.add(revision)
    session.flush()
    return revision


def current_operation_type_revision_id(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
) -> uuid.UUID:
    """The id of the revision a run is proposed or executed under.

    Every application write to an operation type records its revision, so the
    newest revision normally describes the row and this writes nothing. A
    definition changed outside the application (a direct database edit) is
    recorded here when the caller stands in the type's own checkout. From any
    other checkout the revision cannot be written with the type's label, and
    the run is refused rather than recorded under a revision that does not
    describe the policy it would run under.
    """

    # One round trip on the run path: digest the current definition and read
    # the newest revision together.
    latest = session.execute(
        _LATEST_REVISION_MATCHING,
        {
            "definition": json.dumps(operation_type_definition(operation_type)),
            "operation_type_id": operation_type.id,
        },
    ).one_or_none()
    if latest is not None and latest.describes_definition:
        return uuid.UUID(str(latest.id))
    if operation_type.project_branch_id != current_project_branch_id():
        raise OperationValidationError(
            f"operation type {operation_type.name!r} changed without a recorded revision; "
            "save it from its own checkout to record the current definition"
        )
    return record_operation_type_revision(session, operation_type, actor_id=None).id


__all__ = [
    "POLICY_FIELDS",
    "current_operation_type_revision_id",
    "definition_sha256",
    "latest_operation_type_revision",
    "list_operation_type_revisions",
    "operation_type_definition",
    "record_operation_type_revision",
]
