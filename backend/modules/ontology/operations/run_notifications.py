"""In-app notification fan-out for operation run approval requests."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.authz.capabilities import Capability
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.event_payload import operation_event_payload
from backend.modules.permissions.recipients import project_principals_with_capability

#: Proposals nobody was sitting at a keyboard for. The proposer is attributed
#: for audit, but they did not deliberately hand-propose this and so must stay
#: in the approver set -- they are exactly who should be told it is waiting.
_AUTOMATION_PROPOSERS = frozenset({"managed_pipeline", "operational_rule"})


def _notify_approval_requested(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    review: str | None = None,
) -> None:
    """In-app notification fan-out to the project's approvers (owner plus
    project admins) whenever a run lands in pending_approval, or in
    pending_output_review (``review="agent_output"``). Mirrors the
    managed-pipeline writeback review-request notification path."""
    from backend.models.communications.notifications import (
        Notification,
        notification_event_fields,
    )
    from backend.modules.events.bus import build_domain_event, publish_and_persist

    project = session.get(Project, run.project_id)
    if project is None:
        raise OperationValidationError("operation run project is unavailable")
    # Named by the authority the notification is asking someone to exercise, not by
    # a role that currently happens to hold it. This also picks up admins granted
    # through a group -- who were previously never told about work they are
    # responsible for -- and stops notifying deactivated accounts.
    approver_ids = project_principals_with_capability(
        session,
        project_id=run.project_id,
        capability=Capability.OPERATION_RUN_APPROVE,
    )
    # Exclude the proposer only for a DELIBERATE manual proposal - a human who
    # just proposed this by hand doesn't need to be pinged to approve their own
    # action. An automation-proposed operation is the opposite case: the
    # operator configured a rule or triggered a run and stepped away, and the
    # attribution names them as actor rather than as someone in the room. They
    # are exactly who should be told it is waiting.
    #
    # An agent's output arrives minutes after anyone asked for it, so nobody
    # is in the room for that one: every approver is told, proposer included.
    if (
        review is None
        and run.proposed_by is not None
        and run.proposed_by_kind not in _AUTOMATION_PROPOSERS
    ):
        approver_ids.discard(run.proposed_by)
    if not approver_ids:
        return
    event = publish_and_persist(
        session,
        build_domain_event(
            actor_id=run.proposed_by,
            verb="ontology.operation.approval_requested",
            asset_kind="entity",
            asset_id=run.target_entity_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload={
                **operation_event_payload(run, operation_type),
                "managed_pipeline_run_id": (
                    str(run.managed_pipeline_run_id)
                    if run.managed_pipeline_run_id is not None
                    else None
                ),
                # Present only on an output review, so a proposal's payload is
                # exactly what it always was.
                **({"review": review} if review is not None else {}),
            },
        ),
    )
    for user_id in sorted(approver_ids):
        session.add(
            Notification(**notification_event_fields(event), user_id=user_id, delivery="in_app")
        )
