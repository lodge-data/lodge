"""The optional ``project_id`` argument of the agent's ontology read tools.

A person who can read project A reads A's types and entities from any project
in the tenant (rule 2 of the shared ontology), and an agent acts as that person.
The argument names the project to read. It defaults to the project the agent
runs in, and any other project needs ``ontology.data.read`` there for the acting
person, resolved from their live membership and tenant roles. A project the
person cannot read, one that does not exist and one in another tenant all get
the same refusal, so the argument cannot be used to probe for projects.

A principal confined to its home project (a pipeline's agent task, an embedded
app) holds no authority elsewhere, so every other project is refused for it.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.authz.capabilities import Capability
from backend.modules.ontology.read_model_entities import project_tenant_id

PROJECT_ID_PROPERTY: dict[str, Any] = {
    "type": "string",
    "description": (
        "Project to read, by project id. Omit to read the project you are working in. "
        "Any other project works if the person you act for can read its data; its "
        "records are read from its Main branch, whatever branch you have checked out. "
        "Reading never copies or imports anything. Writes still happen only in the "
        "project you are working in. A project the person cannot read answers as not "
        "found."
    ),
}

#: One answer for every project that cannot be read, whatever the reason.
UNREADABLE_PROJECT: dict[str, Any] = {
    "error": "Project not found or not readable",
    "hint": "Omit project_id to read the project you are working in.",
}


def target_project(
    session: Any,
    *,
    home_project_id: uuid.UUID,
    requested: Any,
    auth_user: Any | None,
) -> uuid.UUID | dict[str, Any]:
    """The project to read, or the error to return to the model."""

    text = str(requested).strip() if requested is not None else ""
    if not text:
        return home_project_id
    try:
        project_id = uuid.UUID(text)
    except ValueError:
        return {"error": "project_id must be a project UUID"}
    if project_id == home_project_id:
        return home_project_id
    # The tenant boundary first: a project of another tenant is refused whatever the
    # person's authority, which an administrator without a tenant would otherwise hold.
    if project_tenant_id(session, project_id) != project_tenant_id(session, home_project_id):
        return dict(UNREADABLE_PROJECT)
    if (
        project_capabilities_or_none(
            session, project_id, auth_user, Capability.ONTOLOGY_DATA_READ.value
        )
        is None
    ):
        return dict(UNREADABLE_PROJECT)
    return project_id


__all__ = ["PROJECT_ID_PROPERTY", "UNREADABLE_PROJECT", "target_project"]
