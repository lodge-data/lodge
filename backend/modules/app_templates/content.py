"""Read what an app template project contributes, and keep it as the published snapshot.

The installable set of a template is its entity and relationship types (the
sockets), functions, agent tasks, connectors, pipelines, operation types,
operational rules and apps, from Main and not archived. Tables, transforms,
models, mappings, documents, records and Library folders are never read.
Connectors are read as configuration only: the fields a Library copy carries,
with secrets removed by the connector type's own schema.

Publishing stores that set as a new immutable version of the listing
(``AppTemplateVersion.definition``), read by the publisher, who can read the
project. Installs, updates and the catalog read versions, never the template
project: an installer usually cannot read the
template project at all (another organization's, or one they are not a member
of), and admitting them to it would open its records, not only its
definitions.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.app_templates import AppTemplateVersion
from backend.models.projects.projects import Project
from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.projects.definition_copy import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import IdMap, foreign_reference_problems
from backend.modules.projects.definition_copy.readers import Asset
from backend.modules.projects.definition_copy.template import Template, read_template

#: Template field -> snapshot key, for every kind an app template carries.
SNAPSHOT_KINDS = (
    "entity_types",
    "relationship_types",
    "functions",
    "agent_tasks",
    "connectors",
    "pipelines",
    "operation_types",
    "rules",
    "apps",
)


def read_installable(
    session: Session, project: Project, app_id: uuid.UUID | None = None
) -> Template:
    """Every definition the template installs, read in its own tenant on Main."""
    try:
        return read_template(
            session, project, kinds=frozenset(SNAPSHOT_KINDS), defer_problems=True, app_id=app_id
        )
    except DefinitionCopyError as exc:
        raise AppTemplateError(str(exc)) from exc


def snapshot(template: Template) -> dict[str, Any]:
    """The installable definitions as JSON, exactly as read; refuses a value JSON cannot hold."""
    stored: dict[str, Any] = {}
    for key in SNAPSHOT_KINDS:
        entries = []
        for asset in getattr(template, key):
            try:
                payload = json.loads(json.dumps(asset.payload, default=_json_value))
            except (TypeError, ValueError) as exc:
                raise AppTemplateError(
                    f"{asset.kind.capitalize()} {asset.label!r} holds a value that cannot be "
                    f"published: {exc}"
                ) from exc
            entries.append(
                {
                    "kind": asset.kind,
                    "source_id": str(asset.source_id),
                    "label": asset.label,
                    "payload": payload,
                }
            )
        stored[key] = entries
    return stored


#: Snapshot kind -> what a store listing names under "What it adds", besides the app.
CONTENT_KINDS = ("operation_types", "rules", "pipelines", "agent_tasks", "functions", "connectors")


def contents(template: Template) -> dict[str, list[str]]:
    """The names a store listing shows for what an install adds. Actions use display names."""
    return {
        key: [
            str(asset.payload.get("display_name") or asset.label)
            if key == "operation_types"
            else asset.label
            for asset in getattr(template, key)
        ]
        for key in CONTENT_KINDS
    }


def canonical_json(value: Any) -> str:
    """The one JSON text that update comparisons and the update digest use."""
    return json.dumps(value, sort_keys=True, default=str)


def _json_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    raise TypeError(f"{type(value).__name__} is not JSON")


def snapshot_assets(entries: list[dict[str, Any]]) -> list[Asset]:
    """One snapshot kind as ``Asset`` values; each payload is the stored JSON, not a copy."""
    return [
        Asset(entry["kind"], uuid.UUID(entry["source_id"]), entry["label"], entry["payload"])
        for entry in entries
    ]


def template_from_snapshot(
    definition: dict[str, Any], *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> Template:
    """The published definitions as a ``Template``, as ``read_installable`` returned them.

    Payloads are copies: an install rewrites them, and the row keeps what was published.
    """
    copied = json.loads(json.dumps({key: definition[key] for key in SNAPSHOT_KINDS}))
    return Template(
        project_id=project_id,
        tenant_id=tenant_id,
        tables=[],
        transforms=[],
        mappings=[],
        models=[],
        model_versions=[],
        **{key: snapshot_assets(copied[key]) for key in SNAPSHOT_KINDS},
    )


def published_template(version: AppTemplateVersion, project_id: uuid.UUID) -> Template:
    """The definitions ``version`` of the listing of template project ``project_id`` holds."""
    return template_from_snapshot(
        version.definition, project_id=project_id, tenant_id=version.tenant_id
    )


def template_problems(session: Session, template: Template) -> list[str]:
    """Why a template project cannot be published as it stands; empty when it can."""
    problems = [problem for asset in template.all_assets() for problem in asset.copy_problems]
    if len(template.apps) != 1:
        names = ", ".join(repr(asset.label) for asset in template.apps) or "none"
        problems.append(
            f"an app template has exactly one app, and you can see {len(template.apps)} in "
            f"this project ({names}). An app in someone's My files is visible only to them, "
            "so keep the template's app in Shared files"
        )
    problems.extend(
        foreign_reference_problems(session, template, IdMap(template, template.project_id))
    )
    return problems
