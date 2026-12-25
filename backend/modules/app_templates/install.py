"""Carry out an install plan in the caller's transaction, on Main of the target.

Creates, in order, the added entity types (parents first) and relationship
types, then the functions, agent tasks, connectors, pipelines (triggers
paused), operation types, rules (disabled) and the app with
``lodge.template.json``, each through its kind's normal create path, then the
install record with the version installed, the app as written (the base of a
later update's merge) and the id of everything created. Every installed
definition's id, except a rule's (the rule service chooses it), is reserved
before anything is written, so a definition may name any other by id; one
naming a definition the install leaves out gets the nil UUID. A refusal from
any create path raises ``AppTemplateError`` naming the definition; nothing
commits here, so the caller's rollback undoes the whole install.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplateInstall
from backend.models.base import utcnow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates.errors import AppTemplateConflict, AppTemplateError
from backend.modules.app_templates.fit import Item
from backend.modules.app_templates.fit_prompt import build_fit_prompt
from backend.modules.app_templates.plan import InstallPlan, describe_item
from backend.modules.app_templates.sockets import BINDINGS_FILE
from backend.modules.ontology.rules.authorship import write_operational_rule
from backend.modules.projects.definition_copy import DefinitionCopyError
from backend.modules.projects.definition_copy.creators import (
    create_agent_task_from,
    create_app_from,
    create_entity_type,
    create_function_from,
    create_operation_type_from,
    create_pipeline_from,
    create_relationship_type_from,
)
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.readers import Asset


def execute_install(
    session: Session, plan: InstallPlan, actor_id: uuid.UUID | None
) -> AppTemplateInstall:
    """Create everything the plan installs and the install record. Does not commit."""
    try:
        return _execute(session, plan, actor_id)
    except DefinitionCopyError as exc:
        # An id remap refused: the definition names something the install does not create.
        raise AppTemplateConflict(str(exc)) from exc


def _execute(session: Session, plan: InstallPlan, actor_id: uuid.UUID | None) -> AppTemplateInstall:
    target = plan.target
    ids = IdMap(plan.template, target.id)
    installed_at = utcnow()
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        bind_existing_types(plan, ids)
        for asset in plan.not_installed():
            ids.drop(asset.source_id)
        ids.reserve([*reserved_ids(plan), *(asset.source_id for asset in plan.template.apps)])
        create_definitions(session, plan, ids, actor_id)
        workspace = _app(session, plan, ids, actor_id, installed_at)
        install = AppTemplateInstall(
            tenant_id=target.tenant_id,
            template_id=plan.template_row.id,
            version_id=plan.version.id,
            project_id=target.id,
            app_workspace_id=workspace.id,
            bindings=plan.bindings.choices(),
            base_app=app_base(workspace),
            installed_ids=created_ids(plan, ids),
            installed_by=actor_id,
            installed_at=installed_at,
        )
        install.report = install_report(plan, install.id, workspace.id, ids)
        session.add(install)
        session.flush()
    return install


def reserved_ids(plan: InstallPlan) -> list[uuid.UUID]:
    """Template ids of every item and connector the plan creates with an id chosen first."""
    creators = _reserved_creators(plan)
    return [
        *(item.asset.source_id for item in plan.items if item.fits and item.asset.kind in creators),
        *(asset.source_id for asset in plan.template.connectors),
    ]


def create_definitions(
    session: Session, plan: InstallPlan, ids: IdMap, actor_id: uuid.UUID | None
) -> None:
    """Create the plan's added types, fitting items and connectors, in install order.

    Every id ``reserved_ids`` names must already be reserved in ``ids``.
    """
    creators = _reserved_creators(plan)
    _create_added_types(session, plan, ids, actor_id)
    for kind in ("function", "agent task"):
        _create_items(session, plan, ids, actor_id, kind, creators[kind])
    for asset in plan.template.connectors:
        _connector(session, plan, ids, asset)
    for kind in ("pipeline", "operation type"):
        _create_items(session, plan, ids, actor_id, kind, creators[kind])
    _create_rules(session, plan, ids, actor_id)


def app_base(workspace: AppWorkspace) -> dict[str, Any]:
    """The app's source as Lodge wrote it, kept as the base of the next update's merge."""
    return {
        "source_files": dict(workspace.source_files),
        "source_directories": list(workspace.source_directories),
        "dependencies": dict(workspace.dependencies),
    }


def created_ids(plan: InstallPlan, ids: IdMap) -> dict[str, str]:
    """Template id -> created id, for everything the plan created."""
    created = [
        *(item.asset.source_id for item in plan.items if item.fits),
        *(asset.source_id for asset in plan.added_entity_types()),
        *(asset.source_id for asset in plan.added_relationship_types()),
        *(asset.source_id for asset in plan.template.connectors),
        *(asset.source_id for asset in plan.template.apps),
    ]
    return {str(source_id): str(ids.created[source_id]) for source_id in created}


def install_report(
    plan: InstallPlan, install_id: uuid.UUID, app_id: uuid.UUID, ids: IdMap
) -> dict[str, Any]:
    """The install response, plus every installed definition with its new id."""
    installed = [
        {
            "kind": item.asset.kind,
            "template_name": item.asset.label,
            "name": plan.names.get(item.asset.source_id, item.asset.label),
            "id": str(ids.created[item.asset.source_id]),
        }
        for item in plan.items
        if item.fits
    ]
    for asset in [
        *plan.added_entity_types(),
        *plan.added_relationship_types(),
        *plan.template.connectors,
        *plan.template.apps,
    ]:
        installed.append(
            {
                "kind": asset.kind,
                "template_name": asset.label,
                "name": asset.label,
                "id": str(ids.created[asset.source_id]),
            }
        )
    return {
        "install_id": str(install_id),
        "app_workspace_id": str(app_id),
        "created": plan.created_counts(),
        "needs_fit": [describe_item(item) for item in plan.needs_fit()],
        "fit_prompt": build_fit_prompt(plan),
        "installed": installed,
    }


def bindings_file(
    plan: InstallPlan, operations: dict[str, str | None], installed_at: datetime
) -> str:
    """``lodge.template.json`` for the plan's version and bindings, with the installed
    name of each template operation (``None`` when it is not installed)."""
    content = {
        "template": {
            "id": str(plan.template_row.id),
            "name": plan.template_row.name,
            "version": plan.version.version,
            "installed_at": installed_at.isoformat(),
        },
        "entity_types": dict(plan.bindings.entity_types),
        "relationship_types": dict(plan.bindings.relationship_types),
        "operations": operations,
    }
    return json.dumps(content, indent=2) + "\n"


def _refused(kind: str, name: str, exc: Exception) -> AppTemplateError:
    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
    return AppTemplateError(f"Installing {kind} {name!r} was refused: {detail}")


def guarded(kind: str, name: str, create: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return create(*args, **kwargs)
    except AppTemplateError:
        raise
    except (ValueError, LookupError, HTTPException) as exc:
        raise _refused(kind, name, exc) from exc


def bind_existing_types(plan: InstallPlan, ids: IdMap) -> None:
    """A template type's id names the bound target type, so id references follow the binding."""
    resolved = plan.bindings.resolved
    _bind_existing(
        ids,
        plan.template.entity_types,
        plan.bindings.entity_types,
        plan.bindings.added_entity_types,
        lambda bound: resolved.entity_types[bound].id,
    )
    _bind_existing(
        ids,
        plan.template.relationship_types,
        plan.bindings.relationship_types,
        plan.bindings.added_relationship_types,
        lambda bound: resolved.relationship_types[bound].id,
    )


def _bind_existing(
    ids: IdMap,
    assets: list[Asset],
    bound_names: dict[str, str | None],
    added: frozenset[str],
    bound_id: Callable[[str], uuid.UUID],
) -> None:
    for asset in assets:
        name = asset.payload["name"]
        bound = bound_names[name]
        if bound is not None and name not in added:
            ids.add(asset.source_id, bound_id(bound))


def _create_added_types(
    session: Session, plan: InstallPlan, ids: IdMap, actor_id: uuid.UUID | None
) -> None:
    entity = plan.bindings.entity
    added = plan.added_entity_types()
    by_name = {asset.payload["name"]: asset for asset in added}
    placed: set[str] = set()

    def place(asset: Asset) -> None:
        name = asset.payload["name"]
        if name in placed:
            return
        placed.add(name)
        parent = asset.payload["parent_type"]
        if parent in by_name:
            place(by_name[parent])
        payload = ids.remap(asset.payload, where=f"Entity type {name!r}")
        payload["parent_type"] = entity(parent) if parent else parent
        row = guarded(
            "entity type", name, create_entity_type, session, payload, plan.target, actor_id
        )
        ids.add(asset.source_id, row.id)

    for asset in added:
        place(asset)
    for asset in plan.added_relationship_types():
        name = asset.payload["name"]
        payload = ids.remap(asset.payload, where=f"Relationship type {name!r}")
        payload["from_entity_type"] = entity(payload["from_entity_type"])
        payload["to_entity_type"] = entity(payload["to_entity_type"])
        row = guarded(
            "relationship type",
            name,
            create_relationship_type_from,
            session,
            payload,
            plan.target,
            actor_id,
        )
        ids.add(asset.source_id, row.id)


def _reserved_creators(plan: InstallPlan) -> dict[str, Callable[..., Any]]:
    """Kind -> its create path, for every item kind whose id the install reserves.

    Each is called as ``create(session, payload, project, actor_id, row_id=...)``.
    """
    return {
        "function": partial(
            create_function_from,
            authored_by="app_template",
            package_reason=f"Requested by app template {plan.template_row.name!r}",
        ),
        "agent task": create_agent_task_from,
        "pipeline": create_pipeline_from,
        "operation type": create_operation_type_from,
    }


def _installed_payload(plan: InstallPlan, ids: IdMap, item: Item) -> dict[str, Any]:
    """The rebound definition with ids remapped and its installed name."""
    payload = ids.remap(item.payload, where=_where(item.asset))
    if item.asset.source_id in plan.names:
        payload["name"] = plan.names[item.asset.source_id]
    return payload


def _create_items(
    session: Session,
    plan: InstallPlan,
    ids: IdMap,
    actor_id: uuid.UUID | None,
    kind: str,
    create: Callable[..., Any],
) -> None:
    for item in plan.installed(kind):
        payload = _installed_payload(plan, ids, item)
        guarded(
            kind,
            item.asset.label,
            create,
            session,
            payload,
            plan.target,
            actor_id,
            row_id=ids.created[item.asset.source_id],
        )


def _create_rules(
    session: Session, plan: InstallPlan, ids: IdMap, actor_id: uuid.UUID | None
) -> None:
    """Rules get their id from the rule service, so nothing names one before it exists."""
    for item in plan.installed("rule"):
        row = guarded(
            "rule",
            item.asset.label,
            write_operational_rule,
            session,
            project_id=plan.target.id,
            tenant_id=plan.target.tenant_id,
            actor_id=actor_id,
            values=_installed_payload(plan, ids, item),
        )
        ids.add(item.asset.source_id, row.id)


def _connector(session: Session, plan: InstallPlan, ids: IdMap, asset: Asset) -> None:
    payload = ids.remap(asset.payload, where=_where(asset))
    connector = ConnectorConfig(
        id=ids.created[asset.source_id],
        tenant_id=plan.target.tenant_id,
        project_id=plan.target.id,
        project_branch_id=None,
        connector_type=payload["connector_type"],
        display_name=payload["display_name"],
        config_json=payload["config_json"],
        credentials_encrypted="",
        account_id=None,
        status="disconnected",
    )
    guarded("connector", asset.label, _add, session, connector)


def _where(asset: Asset) -> str:
    return f"{asset.kind.capitalize()} {asset.label!r}"


def _add(session: Session, row: Any) -> Any:
    session.add(row)
    session.flush()
    return row


def app_payload(plan: InstallPlan, ids: IdMap, bindings_json: str) -> dict[str, Any]:
    """The template's app with ids remapped and ``bindings_json`` as ``lodge.template.json``."""
    asset = plan.app
    payload = ids.remap(asset.payload, where=_where(asset))
    payload["source_files"] = {**(payload["source_files"] or {}), BINDINGS_FILE: bindings_json}
    return payload


def _app(
    session: Session,
    plan: InstallPlan,
    ids: IdMap,
    actor_id: uuid.UUID | None,
    installed_at: datetime,
) -> AppWorkspace:
    asset = plan.app
    payload = app_payload(plan, ids, bindings_file(plan, plan.operation_names(), installed_at))
    return guarded(
        "app",
        asset.label,
        create_app_from,
        session,
        payload,
        plan.target,
        actor_id,
        row_id=ids.created[asset.source_id],
    )
