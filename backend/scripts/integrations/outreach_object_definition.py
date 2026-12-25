"""Realize the operational "Outreach" object on a project.

Project-scoped and idempotent. Collapses the two email types into one
operational object: ``email_draft`` (the type the automation's agent creates and
the ``send_approved_email`` operation targets) becomes the Outreach object, and
``email_touch`` (the separate "sent record" type) is deprecated because its role
is folded onto the draft.

The internal type NAME stays ``email_draft`` so existing outreach automations,
the governed send operation, and every existing row keep working unchanged. Only
its presentation and shape change:

  - ``display_name`` -> "Outreach".
  - ``operational_config.states`` gains the full delivery LIFECYCLE
    (drafted -> approved -> sent -> replied -> bounced). Any pre-existing states
    (e.g. needs_review / needs_revision) are preserved; ``initial_state`` and
    ``enabled`` are preserved (enabled forced true). Nothing is removed, so the
    send's ``allowed_source_states=['drafted']`` / ``resulting_state='sent'``
    contract still validates.
  - The sent-record properties email_touch used to carry are folded on as typed
    property definitions: ``provider_message_id``, ``sent_at``,
    ``reply_summary``, ``bounce_reason``. The send stamps ``provider_message_id``
    + ``sent_at`` onto the draft (see the email execution adapter), so a SENT
    draft carries its own delivery record instead of spawning a touch entity.

``email_touch`` is soft-deprecated (``deprecated_at`` set) so no NEW touches are
created; the handful of existing touch rows are left intact (deprecation hides
the type from pickers, it never deletes rows).

The plan is computed by diffing current DB state against the desired state, so a
second run is a no-op and ``--check`` prints exactly what ``--apply`` would do.

Usage:
    # dry-run (default): print the plan, write nothing
    python -m backend.scripts.integrations.outreach_object_definition \\
        --project-id <uuid> --check

    # apply, atomically
    python -m backend.scripts.integrations.outreach_object_definition \\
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
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.service import (
    deprecate_type_definition,
    update_type_definition,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

DRAFT_TYPE = "email_draft"
TOUCH_TYPE = "email_touch"
DISPLAY_NAME = "Outreach"
INITIAL_STATE = "drafted"

# The full delivery lifecycle for the Outreach object, in progression order.
# needs_review / needs_revision are preserved when the live type already
# declares them but are not introduced here: the mandated lifecycle is
# drafted -> approved -> sent -> replied -> bounced.
LIFECYCLE_STATES: list[dict[str, Any]] = [
    {"name": "drafted", "display_name": "Drafted"},
    {"name": "approved", "display_name": "Approved"},
    {"name": "sent", "display_name": "Sent"},
    {"name": "replied", "display_name": "Replied"},
    {"name": "bounced", "display_name": "Bounced", "terminal": True},
]

# email_touch's sent-record fields, folded onto the draft. ``sent_at`` and
# ``provider_message_id`` are stamped by the send; ``reply_summary`` /
# ``bounce_reason`` are populated when a reply/bounce lands the draft in the
# matching lifecycle state.
# Each is stamped once, when the Outreach is sent or bounces: one value per record.
FOLDED_PROPERTIES: list[dict[str, Any]] = [
    {
        "name": "provider_message_id",
        "type": "string",
        "temporal": False,
        "description": "Delivery provider's message id, stamped when the Outreach is sent.",
    },
    {
        "name": "sent_at",
        "type": "date",
        "temporal": False,
        "description": "When the Outreach was sent (ISO 8601), stamped on send.",
    },
    {
        "name": "reply_summary",
        "type": "string",
        "temporal": False,
        "description": "Summary of the recipient's reply, once one arrives.",
    },
    {
        "name": "bounce_reason",
        "type": "string",
        "temporal": False,
        "description": "Why the Outreach bounced, if it did.",
    },
]


def _find_entity_type(
    session: Session, project: Project, name: str
) -> EntityTypeDefinition | None:
    """The project's entity type by name (active or deprecated)."""
    stmt = select(EntityTypeDefinition).where(
        col(EntityTypeDefinition.project_id) == project.id,
        col(EntityTypeDefinition.name) == name,
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == project.tenant_id)
    return session.exec(stmt).first()


def _state_name(state: Any) -> str | None:
    if isinstance(state, str):
        return state
    if isinstance(state, dict):
        name = state.get("name")
        return name if isinstance(name, str) else None
    return None


def desired_operational_config(current: dict[str, Any]) -> dict[str, Any]:
    """Merge the full lifecycle into the current config, preserving extras.

    Existing state entries are kept verbatim (so a second run is a no-op) and
    only the missing lifecycle states are appended. ``enabled`` is forced true
    and ``initial_state`` is preserved (defaulting to ``drafted``)."""
    existing_states = list(current.get("states") or [])
    existing_names = {_state_name(state) for state in existing_states}
    states = list(existing_states)
    for canonical in LIFECYCLE_STATES:
        if canonical["name"] not in existing_names:
            states.append(dict(canonical))
    config = dict(current)
    config["enabled"] = True
    config["states"] = states
    config["initial_state"] = current.get("initial_state") or INITIAL_STATE
    return config


def desired_properties(current: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Fold the sent-record property definitions onto the draft, by name."""
    existing = list(current or [])
    existing_names = {
        prop.get("name") for prop in existing if isinstance(prop, dict)
    }
    props = list(existing)
    for folded in FOLDED_PROPERTIES:
        if folded["name"] not in existing_names:
            props.append(dict(folded))
    return props


def apply(session: Session, project: Project, *, do_write: bool) -> dict[str, Any]:
    draft = _find_entity_type(session, project, DRAFT_TYPE)
    if draft is None:
        return {"status": "email_draft_not_found", "type": DRAFT_TYPE}

    target_config = desired_operational_config(dict(draft.operational_config or {}))
    target_props = desired_properties(list(draft.properties or []))
    draft_current = (
        draft.display_name == DISPLAY_NAME
        and draft.operational_config == target_config
        and draft.properties == target_props
    )

    touch = _find_entity_type(session, project, TOUCH_TYPE)
    touch_needs_deprecation = touch is not None and touch.deprecated_at is None

    result: dict[str, Any] = {
        "email_draft_id": str(draft.id),
        "display_name": {"current": draft.display_name, "desired": DISPLAY_NAME},
        "lifecycle_states": [state["name"] for state in target_config["states"]],
        "folded_properties": [prop["name"] for prop in FOLDED_PROPERTIES],
        "email_draft_current": draft_current,
        "email_touch_present": touch is not None,
        "email_touch_needs_deprecation": touch_needs_deprecation,
        "applied": False,
    }
    result["already_current"] = draft_current and not touch_needs_deprecation
    if result["already_current"]:
        return result

    if do_write:
        if not draft_current:
            update_type_definition(
                session,
                type_id=draft.id,
                display_name=DISPLAY_NAME,
                properties=target_props,
                operational_config=target_config,
            )
        if touch_needs_deprecation and touch is not None:
            deprecate_type_definition(session, touch.id)
        result["applied"] = True
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-id",
        type=uuid.UUID,
        required=True,
        help="Project UUID whose outreach entity types should be updated.",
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
        result = apply(session, project, do_write=do_write)
        if do_write and result.get("applied"):
            session.commit()
        print(json.dumps(result, indent=2, sort_keys=True))
        if result.get("status") == "email_draft_not_found":
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
