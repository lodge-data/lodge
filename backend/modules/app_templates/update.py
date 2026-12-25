"""Apply a planned update of an install, like pulling upstream into a fork.

``execute_update`` carries out an ``UpdatePlan`` in the caller's transaction,
after checking that nothing changed since the preview (``UpdatePlan.digest``)
and that every conflict has the installer's answer. It writes type changes,
new and updated definitions and the merged app through their own services,
then moves the install to the new version with the new version's app as the
base of the next update.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any

from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplateInstall
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.app_templates.app_merge import (
    resolve_app,
)
from backend.modules.app_templates.definition_changes import (
    OPERATION_FIELDS,
)
from backend.modules.app_templates.errors import (
    AppTemplateConflict,
    AppTemplateError,
    AppTemplateNotFound,
)
from backend.modules.app_templates.install import (
    app_base,
    create_definitions,
    created_ids,
    guarded,
)
from backend.modules.app_templates.type_changes import (
    apply_type_patches,
)
from backend.modules.app_templates.update_plan import (
    UpdatePlan,
    UpdateResolutions,
    jsonable,
    takes_template,
)
from backend.modules.app_templates.update_prompt import build_update_prompt
from backend.modules.app_workspaces.service import update_app_workspace
from backend.modules.ontology.operations.operation_types import update_operation_type
from backend.modules.projects.definition_copy import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import UUID_RE


def execute_update(
    session: Session,
    plan: UpdatePlan,
    resolutions: UpdateResolutions,
    *,
    digest: str,
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Apply the plan; returns the update's report. Does not commit."""
    if digest != plan.digest:
        raise AppTemplateConflict(
            "The app, your types or the template changed since you reviewed this update. "
            "Review it again."
        )
    if plan.unanswered:
        raise AppTemplateError(
            "Choose bind, add or skip for "
            + ", ".join(repr(name) for name in plan.unanswered)
            + "."
        )
    conflicted = {change.source_id for change in plan.definitions if change.action == "conflict"}
    problems = [
        f"Choose yours or the template's for {change.kind} {change.name}."
        for change in plan.definitions
        if change.source_id in conflicted - set(resolutions.definitions)
    ] + [
        f"{source_id} has no conflict to resolve."
        for source_id in sorted(set(resolutions.definitions) - conflicted, key=str)
    ]
    if problems:
        raise AppTemplateError(" ".join(problems))
    resolved_app = resolve_app(
        plan.app_merge,
        app_base(plan.app),
        files=resolutions.files,
        dependencies=resolutions.dependencies,
    )
    target = plan.target
    try:
        with tenant_scope(target.tenant_id), selected_branch_scope(None):
            _write(session, plan, resolutions, resolved_app, actor_id)
    except DefinitionCopyError as exc:
        raise AppTemplateConflict(str(exc)) from exc
    return plan.install.updates[-1]


def _write(
    session: Session,
    plan: UpdatePlan,
    resolutions: UpdateResolutions,
    resolved_app: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> None:
    for patch in plan.type_patches:
        guarded(patch.kind, patch.target_name, apply_type_patches, session, [patch])
    reserved = dict(plan.ids.created)
    create_definitions(session, plan.creates, plan.ids, actor_id)
    # Added types and rules take the id their service chooses, not the reserved one
    # the preview's app content names; carry the real id into the app.
    moved = {
        str(before): str(plan.ids.created[source_id])
        for source_id, before in reserved.items()
        if plan.ids.created[source_id] != before
    }
    for side in (resolved_app, plan.theirs_app):
        side["source_files"] = {
            path: _replace_ids(text, moved) for path, text in side["source_files"].items()
        }
    updated: list[str] = []
    for change in plan.definitions:
        if (
            not takes_template(change, resolutions.definitions)
            or change.template is None
            or change.installed_id is None
        ):
            continue
        operation = session.get(OntologyOperationTypeDefinition, change.installed_id)
        if operation is None:
            raise AppTemplateConflict(f"Action {change.name} no longer exists.")
        guarded(
            "operation type",
            change.name,
            update_operation_type,
            session,
            operation_type=operation,
            project=plan.target,
            actor_id=actor_id,
            **{key: change.template[key] for key in OPERATION_FIELDS},
        )
        updated.append(change.name)
    workspace = guarded(
        "app",
        plan.app.name,
        update_app_workspace,
        session,
        workspace=plan.app,
        actor_id=actor_id,
        expected_revision=plan.app.revision,
        source_files=resolved_app["source_files"],
        source_directories=resolved_app["source_directories"],
        dependencies=resolved_app["dependencies"],
        tool_name="app_template.update",
    )
    install = plan.install
    created = created_ids(plan.creates, plan.ids)
    created.pop(str(plan.creates.app.source_id), None)
    report = {
        "from_version": plan.base.version,
        "to_version": plan.new.version,
        "updated_at": utcnow().isoformat(),
        "updated_by": str(actor_id) if actor_id else None,
        "app_revision": workspace.revision,
        "files": {
            change.path: ("resolved" if change.status == "conflict" else change.status)
            for change in plan.app_merge.files
        },
        "type_changes": [asdict(change) for change in plan.type_changes],
        "installed": [
            {"kind": change.kind, "name": plan.creates.names.get(change.source_id, change.name)}
            for change in plan.definitions
            if change.action == "install"
        ],
        "updated": updated,
        "kept": [
            change.name
            for change in plan.definitions
            if change.action == "conflict" and resolutions.definitions[change.source_id] == "yours"
        ],
        "needs_fit": [
            jsonable(asdict(change)) for change in plan.definitions if change.action == "needs_fit"
        ],
        "review": [
            jsonable(asdict(change)) for change in plan.definitions if change.action == "review"
        ],
    }
    report["fit_prompt"] = build_update_prompt(
        template_name=plan.template_row.name,
        app_name=plan.app.name,
        from_version=plan.base.version,
        to_version=plan.new.version,
        type_reviews=[change for change in report["type_changes"] if change["action"] == "review"],
        needs_fit=report["needs_fit"],
        reviews=report["review"],
    )
    install.version_id = plan.new.id
    install.base_app = plan.theirs_app
    install.installed_ids = {**install.installed_ids, **created}
    install.bindings = plan.choices
    install.updates = [*install.updates, report]
    session.add(install)
    session.flush()


def _replace_ids(text: str, moved: dict[str, str]) -> str:
    """Rewrite each moved id in one pass, as ``IdMap.remap`` finds ids, so no id is
    rewritten twice and upper-case spellings are found too."""
    return UUID_RE.sub(lambda match: moved.get(match.group(0).lower(), match.group(0)), text)


def load_install(
    session: Session, project_id: uuid.UUID, install_id: uuid.UUID, *, lock: bool = False
) -> AppTemplateInstall:
    """The project's install ``install_id``; ``lock`` holds it until the transaction ends,
    so two updates of one install run one after the other."""
    query = (
        select(AppTemplateInstall)
        .where(AppTemplateInstall.id == install_id)
        .where(AppTemplateInstall.project_id == project_id)
    )
    install = session.exec(query.with_for_update() if lock else query).first()
    if install is None:
        raise AppTemplateNotFound("No app template install with that id in this project.")
    return install
