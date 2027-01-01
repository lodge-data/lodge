"""``/lodge`` in Slack: the forms a person can open, and what they save.

Slack says only which workspace the command came from. Lodge finds the connections signed
in to it whose Slack app signed the request, matches the person in each one's
organization, and lists the actions there that are offered in Slack. From then on a click
carries an encrypted pointer to one action, and the form runs it as that person.
Forms added or changed on an open branch are listed under that branch's name, so they can
be tried before they are merged. ``/lodge <branch name>`` lists every form as it is there.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.api.connectors.slack_click import (
    ACTION,
    REFUSED,
    SlackCall,
    active_action,
    as_person,
    choices_for,
    explained,
    identified,
    may_act,
    may_see_branches,
    service_scope,
    viewing,
)
from backend.api.ontology.operations import post_operation_run
from backend.api.ontology.operations_schemas import OperationRunCreate
from backend.core.authz.resolver import has_capability
from backend.core.connectors.providers.slack.buttons import (
    Pointer,
    answered_values,
    form_view,
    modal,
    note_block,
    record_options,
    refilled,
    text_blocks,
)
from backend.core.connectors.providers.slack.forms import (
    RECORD,
    SETTING,
    filled,
    menu_blocks,
    respond,
    slack_form,
    with_record,
)
from backend.core.connectors.providers.slack.signing import signing_secret
from backend.core.connectors.providers.slack.writeback import escape_text
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.db.session import get_session
from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)

_NOT_CONNECTED = (
    "This Slack workspace is not connected to Lodge, or its connection needs reconnecting."
)
_NO_FORMS = (
    "There is nothing for you here yet. Someone who edits actions in Lodge can offer one in Slack."
)


#: The most branches one answer lists; Slack takes a limited number of blocks.
_BRANCHES_LISTED = 5
_MORE_BRANCHES = "More branches have forms. Type /lodge and a branch's name to see them."


@dataclass(frozen=True, kw_only=True)
class CommandCall(SlackCall):
    """A person using one connection's forms."""

    response_url: str = ""

    def tell(self, message: dict[str, Any]) -> None:
        try:
            respond(self.response_url, message)
        except ConnectorWriteError:
            logger.warning("could not answer a Slack user", exc_info=True)


def _call(pointer: Pointer, project_id: uuid.UUID, slack_user: Any, response_url: Any = "") -> Any:
    return CommandCall(
        pointer=pointer,
        context=WriteContext(
            session_factory=get_session,
            connector_id=pointer.connector_id,
            project_id=project_id,
            tenant_id=pointer.tenant_id,
            actor_id=None,
            background=True,
            action=ACTION,
        ),
        slack_user=str(slack_user or ""),
        response_url=str(response_url or ""),
    )


def receive_command(
    fields: dict[str, str], signed: Callable[[str | None], bool]
) -> tuple[dict[str, Any] | None, Callable[[], None] | None]:
    """Accept ``/lodge`` at once, and list the person's forms after."""
    team = fields.get("team_id", "")
    with get_session() as session:
        found = session.execute(
            text("SELECT connector_id, tenant_id, project_id FROM lodge_slack_connections(:team)"),
            {"team": team},
        ).all()
    trusted = {
        tenant: signed(signing_secret(tenant)) for tenant in {row.tenant_id for row in found}
    }
    calls = [
        # The source is the action a pointer runs; this one only finds the connection.
        _call(
            Pointer(row.tenant_id, row.connector_id, row.connector_id),
            row.project_id,
            fields.get("user_id"),
            fields.get("response_url"),
        )
        for row in found
        if trusted[row.tenant_id]
    ]
    if not calls:
        if found or not signed(signing_secret(None)):
            raise HTTPException(403, REFUSED)
        return _note(_NOT_CONNECTED), None
    # Slack cannot take back a note sent here, so the list is the first thing shown.
    return None, lambda: send_menu(calls, team, fields.get("text", "").strip())


def _note(said: str) -> dict[str, Any]:
    return {"response_type": "ephemeral", "text": said}


def send_menu(calls: list[CommandCall], team: str, branch: str = "") -> None:
    sections, problems, more = [], [], False
    for call in calls:
        try:
            call = identified(call, team=team)
            with as_person(call) as person, get_session() as session:
                may_act(session, call, person)
                project = session.get(Project, call.context.project_id)
                heading = project.name if project else ""
                if branch:
                    may_see_branches(session, call, person)
                    branches = [_branch(session, call, branch)]
                else:
                    if forms := _forms(session, call):
                        sections.append((escape_text(heading), forms))
                    sees_branches = has_capability(
                        session, call.context.project_id, person, "branch.read"
                    )
                    branches = _branches_with_forms(session, call) if sees_branches else []
                named = [(row.id, f"{heading}, {row.name} branch") for row in branches]
            more = more or len(named) > _BRANCHES_LISTED
            for branch_id, title in named[:_BRANCHES_LISTED]:
                there = replace(call, pointer=replace(call.pointer, branch_id=branch_id))
                with as_person(there), get_session() as session:
                    if forms := _forms(session, there, only_changed=not branch):
                        sections.append((escape_text(title), forms))
        except (ConnectorWriteError, HTTPException) as exc:
            problems.append(explained(exc))
        except Exception:
            logger.exception("could not list a person's Slack forms")
            problems.append(explained(ConnectorWriteError("")))
    message = _note("Lodge" if sections else problems[0] if problems else _NO_FORMS)
    if sections:
        on_branch = any(pointer.branch_id for _, forms in sections for _, pointer in forms)
        message["blocks"] = menu_blocks(sections, named=on_branch)
        if more:
            message["blocks"] += text_blocks(_MORE_BRANCHES)
    calls[0].tell(message)


def _open_branches(call: CommandCall) -> tuple[Any, ...]:
    return (
        ProjectBranch.project_id == call.context.project_id,
        ProjectBranch.status == "active",
        ProjectBranch.purpose == "user",
        col(ProjectBranch.archived_at).is_(None),
    )


def _branches_with_forms(session: Session, call: CommandCall) -> list[ProjectBranch]:
    """The newest open branches where an action offered in Slack was added or changed."""
    offered = select(OntologyOperationTypeDefinition.project_branch_id).where(
        OntologyOperationTypeDefinition.project_id == call.context.project_id,
        OntologyOperationTypeDefinition.status == "active",
        col(OntologyOperationTypeDefinition.parameter_schema).op("?")(SETTING),
        col(OntologyOperationTypeDefinition.project_branch_id).is_not(None),
    )
    return list(
        session.exec(
            select(ProjectBranch)
            .where(*_open_branches(call), col(ProjectBranch.id).in_(offered))
            .order_by(col(ProjectBranch.created_at).desc(), col(ProjectBranch.id))
            .limit(_BRANCHES_LISTED + 1)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _branch(session: Session, call: CommandCall, name: str) -> ProjectBranch:
    """The project's open branch with this name, however it was capitalized."""
    branches = session.exec(
        select(ProjectBranch)
        .where(*_open_branches(call))
        .order_by(func.lower(ProjectBranch.name))
        .execution_options(include_all_project_branches=True)
    ).all()
    exact = [row for row in branches if row.name == name]
    alike = [row for row in branches if row.name.strip().lower() == name.lower()]
    if len(exact or alike) == 1:
        return (exact or alike)[0]
    if alike:
        raise ConnectorWriteError("Several branches have that name. Type it exactly as in Lodge.")
    listed = ", ".join(row.name for row in branches[:10])
    raise ConnectorWriteError(
        f"There is no open branch with that name. Open branches: {listed}."
        if listed
        else "This project has no open branches. Type /lodge for its forms."
    )


def _forms(
    session: Session, call: CommandCall, *, only_changed: bool = False
) -> list[tuple[str, Pointer]]:
    """The forms offered here, or only those this branch added or changed."""
    own = [OntologyOperationTypeDefinition.project_branch_id == call.branch_id]
    actions = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(
            OntologyOperationTypeDefinition.project_id == call.context.project_id,
            OntologyOperationTypeDefinition.status == "active",
            col(OntologyOperationTypeDefinition.parameter_schema).op("?")(SETTING),
            *(own if only_changed else []),
        )
        .order_by(col(OntologyOperationTypeDefinition.display_name))
    ).all()
    out = []
    for action in actions:
        form = _form(session, action)
        if form is not None:
            out.append((form["label"], replace(call.pointer, source=action.id)))
    return out


def _form(session: Session, action: OntologyOperationTypeDefinition) -> dict[str, Any] | None:
    kind = session.exec(
        select(EntityTypeDefinition.display_name).where(
            EntityTypeDefinition.project_id == action.project_id,
            EntityTypeDefinition.name == action.target_entity_type,
        )
    ).first()
    return slack_form(
        action.parameter_schema,
        name=action.name,
        title=action.display_name,
        target=(action.target_entity_type, kind or action.target_entity_type),
    )


def _branch_of(session: Session, call: CommandCall) -> ProjectBranch | None:
    return session.get(ProjectBranch, call.branch_id) if call.branch_id else None


def _offered(
    session: Session, call: CommandCall
) -> tuple[OntologyOperationTypeDefinition, dict[str, Any]]:
    # Its records have moved to Main, or are gone, so the form cannot save where it said.
    if call.branch_id and branch_project_and_status(call.branch_id, session) != (
        call.context.project_id,
        "active",
    ):
        raise ConnectorWriteError("This branch was merged or closed. Type /lodge again.")
    action = active_action(session, call, OntologyOperationTypeDefinition.id == call.pointer.source)
    form = _form(session, action)
    if form is None:
        raise ConnectorWriteError("This form is no longer offered in Slack.")
    return action, form


def receive_interaction(
    payload: dict[str, Any], pointer: Pointer
) -> tuple[dict[str, Any] | None, Callable[[], None] | None]:
    """A click on the list, a search in a form, or a form to save."""
    with service_scope(pointer), get_session() as session:
        connector = session.get(ConnectorConfig, pointer.connector_id)
        if connector is None or connector.tenant_id != pointer.tenant_id:
            raise HTTPException(403, REFUSED)
        project_id = connector.project_id
    user = (payload.get("user") or {}).get("id")
    call = _call(pointer, project_id, user, payload.get("response_url"))
    if payload["type"] == "block_suggestion":
        return _suggest(call, payload), None
    if payload["type"] == "view_submission":
        view = payload["view"]
        saving = modal(view["title"]["text"], text_blocks("Saving…"))
        return {"response_action": "update", "view": saving}, lambda: save_form(call, view)
    _open_form(call, payload)
    return None, None


def _open_form(call: CommandCall, payload: dict[str, Any]) -> None:
    try:
        call = identified(call)
        with as_person(call) as person, get_session() as session:
            may_act(session, call, person)
            action, form = _offered(session, call)
            known = filled(form["values"], {"today": call.today}, action.parameter_schema)
            view = form_view(
                {**form, "values": known},
                with_record(action.parameter_schema),
                sealed=call.pointer.seal(viewer=(call.slack_user, person.user_id)),
                choices=choices_for(session, call.context.project_id),
            )
            if branch := _branch_of(session, call):
                said = f"This saves on the {escape_text(branch.name)} branch, not Main."
                view["blocks"].insert(0, note_block(said))
        call.slack("views.open", {"trigger_id": payload["trigger_id"], "view": view})
    except (ConnectorWriteError, HTTPException) as exc:
        call.tell({**_note(explained(exc)), "replace_original": False})
        return
    call.tell({"delete_original": True})


def _suggest(call: CommandCall, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        call = viewing(call)
        with as_person(call) as person, get_session() as session:
            may_act(session, call, person)
            _, form = _offered(session, call)
            asked = {item["name"]: item.get("choose") for item in form["ask"]}
            wanted = asked.get(payload.get("block_id"))
            if not wanted:
                return {"options": []}
            find = choices_for(session, call.context.project_id)
            found = find(str(wanted), str(payload.get("value") or ""))
    except (ConnectorWriteError, HTTPException):
        return {"options": []}
    return {"options": record_options(found)}


def save_form(call: CommandCall, view: dict[str, Any]) -> None:
    """Run the action as the person, then show the result where the form was."""
    state = (view.get("state") or {}).get("values") or {}
    title = view["title"]["text"]
    try:
        said = _run(identified(call), view, state)
        shown = modal(title, text_blocks(escape_text(said)))
    except Exception as exc:
        if not isinstance(exc, (ConnectorWriteError, HTTPException)):
            logger.exception("a Slack form run failed")
            exc = ConnectorWriteError("")
        # Nothing typed is lost: the form comes back as it was, with the reason on top.
        why = text_blocks(":warning: " + escape_text(explained(exc)))
        blocks = [*why, *refilled(view["blocks"], state)]
        shown = modal(title, blocks, sealed=view["private_metadata"])
    try:
        call.slack("views.update", {"view_id": view["id"], "view": shown})
    except ConnectorWriteError:
        logger.warning("could not show a Slack form's result", exc_info=True)


def _run(call: CommandCall, view: dict[str, Any], state: dict[str, Any]) -> str:
    with as_person(call) as person:
        with get_session() as session:
            may_act(session, call, person)
            action, form = _offered(session, call)
            schema = with_record(action.parameter_schema)
            answers = answered_values({**form, "values": {}}, schema, state)
            try:
                record_id = uuid.UUID(str(answers.pop(RECORD, "")))
            except ValueError:
                raise ConnectorWriteError("Choose who or what this is about.") from None
            record = session.get(Entity, record_id)
            if record is None or record.project_id != call.context.project_id:
                raise ConnectorWriteError("Lodge can no longer find that record.")
            facts = {**answers, "today": call.today, "record": record.canonical_name}
            parameters = {**filled(form["values"], facts, schema), **answers}
            action_id, name = action.id, record.canonical_name
            branch = _branch_of(session, call)
            where = f" on the {branch.name} branch" if branch else ""
        run = post_operation_run(
            OperationRunCreate(
                operation_type_id=action_id,
                target_entity_id=record_id,
                parameters=parameters,
                source_refs=[
                    {"kind": "slack_form", "connector_id": str(call.pointer.connector_id)}
                ],
                execute=True,
            ),
            project_id=call.context.project_id,
            app_workspace_id=None,
            # The hash changes each time the form comes back, so a corrected one is a new run.
            idempotency_key=f"slack:{view['id']}:{view.get('hash') or ''}",
            user=person,
        )
    if run.status in ("failed", "cancelled", "rejected"):
        raise ConnectorWriteError("Lodge could not finish it.")
    if run.status == "pending_approval":
        return f"{form['label']} for {name}: sent for approval{where}."
    return f"{form['label']} for {name}: saved{where}."
