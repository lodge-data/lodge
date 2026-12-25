"""Apply the multi-recipient outreach definition to ``send_approved_email``.

Project-scoped and idempotent. Upgrades a project's governed
``send_approved_email`` operation so one email reaches every recipient contact
and marks the target organization and recipients contacted:

  - ``effect_schema``: a send-audit ``update_target_properties`` that references
    the draft's ``recipients`` / ``recipient_email`` / ``recipient_name`` /
    ``subject`` / ``body`` (making them reviewer-editable before approval), an
    ``update_entity_state`` that moves the target entity named by the draft's
    configured target property to ``contacted`` via a
    ``target_property_entity:<target_property>`` ref, and a second
    ``update_entity_state`` that marks every recipient person the draft was
    ``drafted_to`` contacted via a ``linked_all:drafted_to`` ref (a draft with
    no ``drafted_to`` edges is a clean no-op).
  - ``parameter_schema``: keeps the computed, readonly ``provider_message_id``.

The ``recipients`` payload and the multi-``To`` send live in the ``email``
execution adapter; the contacted transitions and editable surface live in this
``effect_schema``. The adapter falls back to the single ``recipient_email``
when a draft carries no ``recipients`` list.

The operation must already exist; this script only rewrites its
``effect_schema`` / ``parameter_schema`` and preserves every other field. A
second run is a no-op.

Usage:
    # dry-run (default): print what would change, write nothing
    python -m backend.scripts.integrations.multi_recipient_outreach_operation \\
        --project-id <uuid> --check

    # apply, atomically
    python -m backend.scripts.integrations.multi_recipient_outreach_operation \\
        --project-id <uuid> --apply
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import update_operation_type
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

OPERATION_NAME = "send_approved_email"
CONTACTED_STATE = "contacted"
DEFAULT_TARGET_PROPERTY = "target_organization"


def desired_effect_schema(
    target_property: str = DEFAULT_TARGET_PROPERTY,
) -> dict[str, Any]:
    return {
        "version": 1,
        "effects": [
            {
                "kind": "update_target_properties",
                "properties": {
                    "sent_recipients": {"target_property": "recipients"},
                    "sent_recipient_email": {"target_property": "recipient_email"},
                    "sent_recipient_name": {"target_property": "recipient_name"},
                    "sent_subject": {"target_property": "subject"},
                    "sent_body": {"target_property": "body"},
                },
            },
            {
                "kind": "update_entity_state",
                "entity_ref": f"target_property_entity:{target_property}",
                "state": CONTACTED_STATE,
            },
            {
                # Mark every recipient person the draft was drafted_to contacted
                # so a person tied to multiple organizations is never emailed twice.
                "kind": "update_entity_state",
                "entity_ref": "linked_all:drafted_to",
                "state": CONTACTED_STATE,
            },
        ],
    }


DESIRED_EFFECT_SCHEMA: dict[str, Any] = desired_effect_schema()

DESIRED_PARAMETER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "provider_message_id": {"type": "string", "readonly": True},
    },
}


def _find_operation(
    session: Session, project: Project
) -> OntologyOperationTypeDefinition | None:
    stmt = (
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project.id)
        .where(OntologyOperationTypeDefinition.name == OPERATION_NAME)
        .where(OntologyOperationTypeDefinition.status == "active")
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(OntologyOperationTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(OntologyOperationTypeDefinition.tenant_id == project.tenant_id)
    return session.exec(stmt).first()


def _types_declaring_contacted(session: Session, project: Project) -> list[str]:
    stmt = select(EntityTypeDefinition).where(
        EntityTypeDefinition.project_id == project.id,
        col(EntityTypeDefinition.deprecated_at).is_(None),
    )
    names: list[str] = []
    for row in session.exec(stmt).all():
        states = (row.operational_config or {}).get("states") or []
        for state in states:
            name = state.get("name") if isinstance(state, dict) else state
            if name == CONTACTED_STATE:
                names.append(row.name)
                break
    return names


def apply(
    session: Session,
    project: Project,
    *,
    do_write: bool,
    target_property: str = DEFAULT_TARGET_PROPERTY,
) -> dict[str, Any]:
    operation = _find_operation(session, project)
    if operation is None:
        return {"status": "operation_not_found", "operation": OPERATION_NAME}

    effect_schema = desired_effect_schema(target_property)
    already = (
        operation.effect_schema == effect_schema
        and operation.parameter_schema == DESIRED_PARAMETER_SCHEMA
    )
    contacted_types = _types_declaring_contacted(session, project)
    result: dict[str, Any] = {
        "operation_id": str(operation.id),
        "operation": OPERATION_NAME,
        "already_current": already,
        "types_declaring_contacted": sorted(contacted_types),
        "applied": False,
    }
    if not contacted_types:
        # Advisory only: the runtime validates the state against the resolved
        # target entity's type at execution time and fails loudly if absent.
        result["warning"] = (
            f"no active entity type in the project declares a {CONTACTED_STATE!r} "
            "state; the send will fail at execution until the target entity type declares it"
        )
    if already:
        return result

    if do_write:
        update_operation_type(
            session,
            operation_type=operation,
            project=project,
            display_name=operation.display_name,
            description=operation.description,
            parameter_schema=DESIRED_PARAMETER_SCHEMA,
            allowed_source_states=list(operation.allowed_source_states or []),
            resulting_state=operation.resulting_state,
            approval_policy=operation.approval_policy,
            side_effect_kind=operation.side_effect_kind,
            execution_adapter=operation.execution_adapter,
            adapter_config=operation.adapter_config,
            effect_schema=effect_schema,
        )
        result["applied"] = True
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-id",
        type=uuid.UUID,
        required=True,
        help="Project UUID whose send_approved_email operation should be updated.",
    )
    parser.add_argument(
        "--target-property",
        default=DEFAULT_TARGET_PROPERTY,
        help="Draft property name referencing the target entity (default: target_organization).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes (atomically). Without it the run is a dry-run.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Force dry-run: print the plan and write nothing (default).",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    do_write = args.apply and not args.check
    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, args.project_id)
        if project is None:
            print(f"project {args.project_id} not found", file=sys.stderr)
            return 1
        result = apply(
            session,
            project,
            do_write=do_write,
            target_property=args.target_property,
        )
        if do_write and result.get("applied"):
            session.commit()
        print(json.dumps(result, indent=2, sort_keys=True))
        if result.get("status") == "operation_not_found":
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
