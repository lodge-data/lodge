"""Resolve the definitions needed by one app before its snapshot is published."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import deque
from dataclasses import dataclass, replace

from backend.modules.app_templates.content import SNAPSHOT_KINDS, snapshot
from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.app_templates.operation_refs import walk_operation
from backend.modules.app_templates.pipeline_refs import walk_pipeline, walk_rule
from backend.modules.app_templates.sockets import BINDINGS_FILE, template_ontology
from backend.modules.app_templates.walk import ENTITY, RELATIONSHIP, Walk
from backend.modules.projects.definition_copy.ids import uuids_in_value
from backend.modules.projects.definition_copy.readers import Asset
from backend.modules.projects.definition_copy.template import Template

# Literal options accepted by the app SDK. Computed values require publisher review.
_OPTION_KIND = {
    "entityType": ENTITY,
    "targetEntityType": ENTITY,
    "entity_type": ENTITY,
    "relationshipType": RELATIONSHIP,
    "relationship_type": RELATIONSHIP,
    "operationTypeName": "operation type",
    "operation_type_name": "operation type",
}
# The sections of an app's bindings file and the kind each one names.
_BINDING_KIND = {
    "entity_types": ENTITY,
    "relationship_types": RELATIONSHIP,
    "operations": "operation type",
}
_LITERAL_OPTION = re.compile(
    r"""(?<![\w$])["']?(?P<option>"""
    + "|".join(_OPTION_KIND)
    + r""")["']?\s*:\s*(?P<quote>["'])(?P<value>[^"'\r\n\\]+)(?P=quote)"""
)


def _bound_names(source: str | None) -> list[tuple[str, str]]:
    """Every (kind, name) the app's bindings file binds a socket to.

    The file is the app's own declaration of what it uses: an app that reads
    its names through it cannot run without them, so each one is a
    dependency, the same as an id written in its code. A file that does not
    parse is refused rather than publishing an app without its types.
    """
    if source is None:
        return []
    try:
        manifest = json.loads(source)
    except json.JSONDecodeError as error:
        raise AppTemplateError(f"{BINDINGS_FILE} is not valid JSON: {error.msg}.") from None
    if not isinstance(manifest, dict):
        raise AppTemplateError(f"{BINDINGS_FILE} must be a JSON object.")
    bound: list[tuple[str, str]] = []
    for section, kind in _BINDING_KIND.items():
        values = manifest.get(section) or {}
        if not isinstance(values, dict):
            raise AppTemplateError(f"{BINDINGS_FILE} {section} must map each socket to a name.")
        bound.extend((kind, name) for name in values.values() if isinstance(name, str) and name)
    return bound


@dataclass
class PublicationSelection:
    template: Template
    reasons: dict[uuid.UUID, str]
    candidates: list[Asset]
    mentioned: set[uuid.UUID]


def select_app(
    project: Template, app_id: uuid.UUID, additional: list[uuid.UUID]
) -> PublicationSelection:
    """Take the transitive closure of explicit references and publisher-confirmed uses."""
    assets = {asset.source_id: asset for asset in project.all_assets()}
    app = assets.get(app_id)
    if app is None or app.kind != "app":
        raise AppTemplateError("Choose an available app from this project.")
    reasons = {app_id: "Selected app"}
    for extra in additional:
        if extra not in assets or assets[extra].kind == "app":
            raise AppTemplateError(
                "Choose additional dependencies from this project's definitions."
            )
        reasons[extra] = "Selected by publisher for a runtime dependency"
    queue = deque(reasons)
    ontology = template_ontology(project.entity_types, project.relationship_types)
    types = {
        (asset.kind, asset.label): asset.source_id
        for asset in [*project.entity_types, *project.relationship_types, *project.operation_types]
    }
    mentioned: set[uuid.UUID] = set()
    while queue:
        asset = assets[queue.popleft()]
        references = uuids_in_value(asset.payload)
        walk = Walk(ontology)
        if asset.kind == "app":
            for kind, name in _bound_names(asset.payload["source_files"].get(BINDINGS_FILE)):
                target = types.get((kind, name))
                if target is not None:
                    mentioned.add(target)
                    references.add(target)
            for source in asset.payload["source_files"].values():
                for match in _LITERAL_OPTION.finditer(source):
                    target = types.get((_OPTION_KIND[match["option"]], match["value"]))
                    if target is not None:
                        mentioned.add(target)
        elif asset.kind == "operation type":
            walk_operation(asset.payload, walk)
        elif asset.kind == "pipeline":
            walk_pipeline(asset.payload, walk)
        elif asset.kind == "rule":
            walk_rule(asset.payload, walk)
        elif asset.kind == ENTITY:
            walk.entity(asset.payload.get("parent_type"))
        elif asset.kind == RELATIONSHIP:
            walk.entity(asset.payload.get("from_entity_type"))
            walk.entity(asset.payload.get("to_entity_type"))
        for ref in walk.refs:
            target = types.get((ref.kind, ref.name))
            if target is not None:
                references.add(target)
        for target in references:
            if target in reasons or target not in assets:
                continue
            if assets[target].kind == "app":
                raise AppTemplateError(
                    f"{asset.label} depends on another app, {assets[target].label}."
                )
            reasons[target] = f"Required by {asset.label}"
            queue.append(target)
    scoped = replace(project)
    for kind in SNAPSHOT_KINDS:
        included = [asset for asset in getattr(project, kind) if asset.source_id in reasons]
        setattr(scoped, kind, included)
    return PublicationSelection(
        scoped, reasons, [a for a in assets.values() if a.kind != "app"], mentioned
    )


def snapshot_digest(template: Template) -> str:
    data = json.dumps(snapshot(template), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()
