"""``manage_record_access``: read access setup, draft a change, check who sees what.

The in-app agent drafts record-level access changes for a person to approve,
through the same functions the public API routes use. It never applies a
change: approval, rejection and revert happen on the approval card in Lodge.
Each action checks the person's own tenant capability, as the routes do.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from backend.api.admin_access import change_sets, who_sees_what
from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.auth.base import AuthUser
from backend.core.authz.tenant_capabilities import has_tenant_capability
from backend.modules.permissions.access_changes import operations as ops

_CAPABILITY = {
    "get_setup": "access.rules.read",
    "get_change": "access.rules.read",
    "validate": "access.rules.write",
    "draft": "access.rules.write",
    "explain_person": "access.check",
    "explain_record": "access.check",
    "who_sees_what": "access.check",
}
ACTIONS = tuple(_CAPABILITY)
WHO_SEES_WHAT_WAIT_SECONDS = 90
POLL_SECONDS = 1.0


class AccessChangeTool(Tool):
    def __init__(self, *, project_id: uuid.UUID, auth_user: AuthUser | None):
        self._project_id = project_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "manage_record_access"

    def search_hint(self) -> str | None:
        return "who sees what, record access, permissions, roles, members, grant, restrict"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Change who can see which records in this project, with a person approving. "
                "get_setup reads dimensions, keys, rules in plain English, roles, members and "
                "person links. validate checks a draft exactly as approval would. draft saves "
                "it and posts an approval card; it changes no access. get_change returns the "
                "preview: per person, records seen before and after, and warnings. "
                "explain_person and explain_record give one-line reasons for a drafted change "
                "(pass change_id), and who_sees_what reads live access (pass change_id after "
                "approval to confirm it matches the preview). Check your draft before you tell "
                "the person it is ready. The approval card shows each affected person's records "
                "and lets the approver view the project as that person, read only. You cannot "
                "approve, reject or revert a change, or view as anyone."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "draft": {
                        "type": "object",
                        "description": (
                            "For validate and draft: {title, summary, operations, "
                            "idempotency_key}. Each operation has an op tag such as "
                            "create_key, create_rule, update_rule, delete_rule, create_role, "
                            "set_member_role, remove_member, set_person_links or "
                            "approve_rule_inputs. A rule that follows linked records gives "
                            "nobody access until what it reads is approved: get_setup shows "
                            "each rule's input_approval state, and approve_rule_inputs "
                            "approves it for a rule saved earlier without approval."
                        ),
                    },
                    "change_id": {"type": "string"},
                    "principal_kind": {
                        "type": "string",
                        "enum": ["user", "service_account", "guest"],
                    },
                    "principal_id": {"type": "string"},
                    "record_id": {"type": "string"},
                    "view": {"type": "string", "enum": ["summary", "person", "record"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "required": ["action"],
            },
        }

    def paged_collections(self) -> dict[str, PageSpec]:
        # One person's records after a change is the project-sized list here.
        # The rest are bounded by configuration: rules, roles and members.
        return {
            "records": PageSpec(
                path="records",
                carry_params=("action", "change_id", "principal_kind", "principal_id"),
            )
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # A draft writes a pending change and a card, never access itself.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        return None

    async def execute(self, tool_input: dict) -> Any:
        action = tool_input.get("action")
        if action not in ACTIONS:
            return {"error": f"action must be one of {', '.join(ACTIONS)}", "retryable": False}
        user = self._auth_user
        if user is None or not has_tenant_capability(user, _CAPABILITY[action]):
            return {
                "error": f"This needs the {_CAPABILITY[action]} permission, which you do not have.",
                "retryable": False,
            }
        try:
            if action == "who_sees_what":
                return await self._who_sees_what(user, tool_input)
            return await asyncio.to_thread(self._run, action, user, tool_input)
        except HTTPException as exc:
            return {"error": str(exc.detail), "status": exc.status_code, "retryable": False}
        except (ValidationError, ValueError) as exc:
            return {"error": str(exc), "retryable": False}

    def _run(self, action: str, user: AuthUser, tool_input: dict) -> Any:
        project = self._project_id
        if action == "get_setup":
            return change_sets.get_access_setup(project, user=user)
        if action in {"validate", "draft"}:
            draft = ops.ChangeSetDraft.model_validate(tool_input.get("draft") or {})
            if action == "validate":
                return change_sets.check_draft(project, draft, user)
            read, created = change_sets.save_draft(project, draft, user, "in_app_agent")
            return {"change": read, "created": created}
        change_id = uuid.UUID(str(tool_input.get("change_id")))
        if action == "get_change":
            return change_sets.get_access_change(project, change_id, user=user)
        if action == "explain_person":
            return who_sees_what.explain_change_for_person(
                project,
                change_id,
                tool_input.get("principal_kind") or "user",
                str(tool_input.get("principal_id")),
                limit=int(tool_input.get("limit") or 100),
                offset=int(tool_input.get("offset") or 0),
                user=user,
            )
        return who_sees_what.explain_change_for_record(
            project, change_id, uuid.UUID(str(tool_input.get("record_id"))), user=user
        )

    async def _who_sees_what(self, user: AuthUser, tool_input: dict) -> Any:
        request = who_sees_what.WhoSeesWhatRequest(
            view=tool_input.get("view") or "summary",
            change_set_id=tool_input.get("change_id"),
            principal_kind=tool_input.get("principal_kind"),
            principal_id=tool_input.get("principal_id"),
            record_id=tool_input.get("record_id"),
        )
        started = await asyncio.to_thread(
            who_sees_what.start_who_sees_what, self._project_id, request, user=user
        )
        job_id = uuid.UUID(str(started["job_id"]))
        deadline = time.monotonic() + WHO_SEES_WHAT_WAIT_SECONDS
        while True:
            job = await asyncio.to_thread(
                who_sees_what.get_who_sees_what, self._project_id, job_id, user=user
            )
            if job["status"] in {"succeeded", "failed", "cancelled"}:
                return job
            if time.monotonic() >= deadline:
                return {
                    "job_id": str(job_id),
                    "status": job["status"],
                    "note": "Still running. Call who_sees_what again later for a fresh read.",
                }
            await asyncio.sleep(POLL_SECONDS)
