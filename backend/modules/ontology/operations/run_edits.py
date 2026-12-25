"""Pre-decision edits to a pending operation run.

Split out of ``run_lifecycle.py`` to keep that module under the hand-authored
size limit. These are the two paths that change a pending run's inputs rather
than its status: the parameters the effects read, and the target entity
properties they read through. Both are branch-safe the same way every other
governed transition is -- the edit is applied inside the run's recorded
checkout.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.approver_policy import (
    RunApprover,
    check_run_decision,
)
from backend.modules.ontology.operations.editable_surface import (
    editable_target_properties,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.output_review import PENDING_OUTPUT_REVIEW
from backend.modules.ontology.operations.person_decision import clear_person_decision
from backend.modules.ontology.operations.run_lifecycle import (
    _load_pending_run_context,
    _record_event,
)
from backend.modules.ontology.operations.run_scope import (
    in_recorded_scope as _in_recorded_scope,
)
from backend.modules.ontology.operations.run_validation import merge_operation_parameters
from backend.modules.permissions.data_access.operation_gate import (
    FieldWriteRefused,
    OperationRefused,
)


def update_operation_run_parameters(
    session: Session,
    *,
    run: OntologyOperationRun,
    parameters: dict[str, Any],
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    approver: RunApprover | None = None,
    automated_caller: str | None = None,
    by_person: bool = False,
) -> OntologyOperationRun:
    """Edit a pending run's parameters before deciding. Merges the incoming
    values onto the current ones, refuses to touch a readonly parameter, and
    validates the result against the operation's parameter schema. An agent's
    held output is edited only by someone who could approve it
    (``_require_output_reviewer``). An edit no person made withdraws the
    person's decision the run carried, which was about other values."""

    def _apply() -> OntologyOperationRun:
        operation_type, _ = _load_pending_run_context(
            session,
            run,
            caller_capabilities=caller_capabilities,
            automated_caller=automated_caller,
        )
        _require_output_reviewer(
            session,
            run=run,
            operation_type=operation_type,
            caller_capabilities=caller_capabilities,
            approver=approver,
        )
        merged, changed = merge_operation_parameters(
            operation_type, dict(run.parameters or {}), parameters or {}
        )
        run.parameters = merged
        if not by_person:
            clear_person_decision(run)
        session.add(run)
        from backend.modules.document_citations.run_citations import (
            record_run_citation_verification,
        )

        record_run_citation_verification(
            session, run, actor=actor_id, capabilities=caller_capabilities
        )
        _record_event(
            session,
            run,
            "edited",
            actor_id=actor_id,
            payload={"target": "parameters", "changed": changed},
        )
        return run

    return _in_recorded_scope(run, _apply, session=session)


def update_operation_run_target_properties(
    session: Session,
    *,
    run: OntologyOperationRun,
    properties: dict[str, Any],
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    approver: RunApprover | None = None,
    automated_caller: str | None = None,
) -> OntologyOperationRun:
    """Edit the target entity's properties the operation's effects read, via
    the governed entity-property update path. Only effect-referenced,
    non-readonly properties are editable, and only when the caller's own write
    access admits each of them."""
    from backend.modules.ontology.entity_profiles.service import (
        update_entity_profile_overrides,
    )
    from backend.modules.ontology.source_writeback.scope import note_manual_edit

    def _apply() -> OntologyOperationRun:
        operation_type, target = _load_pending_run_context(
            session,
            run,
            caller_capabilities=caller_capabilities,
            automated_caller=automated_caller,
        )
        _require_output_reviewer(
            session,
            run=run,
            operation_type=operation_type,
            caller_capabilities=caller_capabilities,
            approver=approver,
        )
        editable = editable_target_properties(operation_type)
        # Editability says which properties this OPERATION may touch. Whether this
        # CALLER may touch them is answered once, by the profile write front door.
        for name, _value in (properties or {}).items():
            if name not in editable:
                raise OperationValidationError(
                    f"property {name!r} is not editable by this operation"
                )
            if editable[name]:
                raise OperationValidationError(
                    f"property {name!r} is read-only and cannot be edited"
                )
        if properties:
            # The profile write front door checks the canonical ``write``
            # requirement of the target and each named property for the caller.
            previous = dict(target.properties or {})
            try:
                update_entity_profile_overrides(
                    session,
                    target,
                    actor_id=actor_id,
                    authority="principal",
                    properties=properties,
                )
            except FieldWriteRefused:
                # Answered as the structured 403 that names the fields.
                raise
            except OperationRefused as exc:
                # Stated in this domain's vocabulary so the route turns it into the
                # 403 it produces for every other refusal on an operation run. The
                # message names neither the requirement nor a value.
                raise OperationPolicyError(
                    "these properties cannot be edited by this caller"
                ) from exc
            # Written back to the source cells the values came from, or refused
            # (SourceWritebackRefused, a 409) before the caller commits.
            note_manual_edit(
                session,
                target,
                flat=properties,
                dated={},
                previous=previous,
                actor_id=actor_id,
            )
        _record_event(
            session,
            run,
            "edited",
            actor_id=actor_id,
            payload={"target": "target_properties", "changed": sorted(properties or {})},
        )
        # These edits live on the target, not the run, so stamp the run: its
        # review_version must move, or an approval of what the reviewer saw
        # before this edit would still match.
        run.updated_at = datetime.now(timezone.utc)
        session.add(run)
        return run

    return _in_recorded_scope(run, _apply, session=session)


def _require_output_reviewer(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    caller_capabilities: frozenset[str] | None,
    approver: RunApprover | None,
) -> None:
    """Only someone who could approve an agent's held output may change it.

    Approval applies whatever the run holds at that moment, so an edit is
    itself part of the decision: a proposer-grade editor, or the launcher when
    self-approval is off, must not be able to rewrite values a reviewer then
    approves on sight.
    """
    if run.status != PENDING_OUTPUT_REVIEW:
        return
    if "operation.run.approve" not in (caller_capabilities or frozenset()):
        raise OperationPolicyError(
            "editing an agent's output held for review needs operation.run.approve"
        )
    check_run_decision(
        session, operation_type=operation_type, run=run, approver=approver, decision="approve"
    )
