"""How an update answers the new version's sockets from the install's earlier answers.

A socket the base version also had is established: it keeps the type it
resolved to, under its new name if the template renamed it, or is skipped when
that type is gone. A socket new in this version takes the installer's answer.
"""

from __future__ import annotations

import uuid
from collections.abc import Container
from typing import Any

from backend.models.app_templates import AppTemplateInstall
from backend.modules.app_templates.bindings import (
    Bindings,
    InstallBindings,
    SocketChoice,
)
from backend.modules.app_templates.sockets import (
    Ontology,
    suggest_entity,
    suggest_relationship,
)
from backend.modules.app_templates.type_changes import (
    Socket,
    TypeChange,
    TypeKind,
)
from backend.modules.projects.definition_copy.readers import (
    Asset,
)
from backend.modules.projects.definition_copy.template import Template

_SOCKET_KEYS: dict[str, str] = {
    "entity type": "entity_types",
    "relationship type": "relationship_types",
}


def socket_matches(
    install: AppTemplateInstall, base_t: Template, new_t: Template, target: Ontology
) -> tuple[list[Socket], list[TypeChange], list[tuple[TypeKind, Asset, str | None]], list[Asset]]:
    """Established sockets, review notes for bound types now gone, dropped and new sockets."""
    sockets: list[Socket] = []
    gone: list[TypeChange] = []
    dropped: list[tuple[TypeKind, Asset, str | None]] = []
    fresh: list[Asset] = []
    kinds: list[tuple[TypeKind, list[Asset], list[Asset], Container[str]]] = [
        ("entity type", base_t.entity_types, new_t.entity_types, target.entity_types),
        (
            "relationship type",
            base_t.relationship_types,
            new_t.relationship_types,
            target.relationship_types,
        ),
    ]
    for kind, base_assets, new_assets, available in kinds:
        answers = install.bindings.get(_SOCKET_KEYS[kind], {})
        base_by_id = {asset.source_id: asset for asset in base_assets}
        new_ids = {asset.source_id for asset in new_assets}
        for asset in new_assets:
            base_asset = base_by_id.get(asset.source_id)
            if base_asset is None:
                fresh.append(asset)
                continue
            answer = answers.get(base_asset.payload["name"], {"skip": True})
            resolved = _resolved(answer, base_asset.payload["name"])
            if resolved is not None and resolved not in available:
                gone.append(
                    TypeChange(
                        kind,
                        asset.payload["name"],
                        resolved,
                        f"Your {kind} {resolved} no longer exists, so nothing in this update "
                        "that uses it is installed.",
                        "review",
                    )
                )
                resolved = None
            sockets.append(
                Socket(kind, asset.source_id, base_asset, asset, resolved, bool(answer.get("add")))
            )
        for asset in base_assets:
            if asset.source_id not in new_ids:
                resolved = _resolved(
                    answers.get(asset.payload["name"], {"skip": True}), asset.payload["name"]
                )
                dropped.append((kind, asset, resolved if resolved in available else None))
    return sockets, gone, dropped, fresh


def _resolved(answer: dict[str, Any], name: str) -> str | None:
    """The installer's type a stored socket answer names, or ``None`` for a skip."""
    return answer.get("bind") or (name if answer.get("add") else None)


def new_socket_listing(
    template: Ontology,
    target: Ontology,
    established: dict[str, Socket],
    fresh: list[Asset],
) -> dict[str, list[dict[str, Any]]]:
    fresh_names = {asset.payload["name"] for asset in fresh}
    entity_suggestions: dict[str, str | None] = {
        name: socket.resolved
        for name, socket in established.items()
        if socket.kind == "entity type"
    }
    for name, shape in template.entity_types.items():
        if name in fresh_names:
            entity_suggestions[name] = suggest_entity(shape, target)
    return {
        "entity_types": [
            {
                "name": shape.name,
                "display_name": shape.display_name,
                "description": shape.description,
                "stratum": shape.stratum,
                "states": list(shape.states),
                "properties": sorted(template.properties_of(shape.name)),
                "suggestion": entity_suggestions[shape.name],
            }
            for shape in template.entity_types.values()
            if shape.name in fresh_names
        ],
        "relationship_types": [
            {
                "name": shape.name,
                "display_name": shape.display_name,
                "description": shape.description,
                "from_entity_type": shape.from_type,
                "to_entity_type": shape.to_type,
                "resolved_from": entity_suggestions.get(shape.from_type, shape.from_type),
                "resolved_to": entity_suggestions.get(shape.to_type, shape.to_type),
                "suggestion": suggest_relationship(shape, target, entity_suggestions),
            }
            for shape in template.relationship_types.values()
            if shape.name in fresh_names
        ],
    }


def update_request(
    established: dict[str, Socket], fresh: list[Asset], answers: InstallBindings
) -> tuple[InstallBindings, list[str]]:
    """Established sockets keep their resolution; new ones take the request's answers.

    An unanswered new socket is skipped in the plan and listed. An established
    link whose endpoint now resolves to nothing is skipped too.
    """
    entity: dict[str, SocketChoice] = {}
    link: dict[str, SocketChoice] = {}
    unanswered: list[str] = []
    for asset in fresh:
        name = asset.payload["name"]
        given = answers.entity_types if asset.kind == "entity type" else answers.relationship_types
        choice = given.get(name)
        if choice is None:
            unanswered.append(name)
            choice = SocketChoice(skip=True)
        (entity if asset.kind == "entity type" else link)[name] = choice
    for name, socket in established.items():
        if socket.kind == "entity type":
            entity[name] = _resolved_choice(socket.resolved)
    for name, socket in established.items():
        if socket.kind == "relationship type":
            ends = (socket.new.payload["from_entity_type"], socket.new.payload["to_entity_type"])
            orphaned = any(end in entity and entity[end].skip for end in ends)
            link[name] = _resolved_choice(None if orphaned else socket.resolved)
    return InstallBindings(entity_types=entity, relationship_types=link), unanswered


def _resolved_choice(resolved: str | None) -> SocketChoice:
    return SocketChoice(skip=True) if resolved is None else SocketChoice(bind=resolved)


def base_request(
    sockets: list[Socket],
    removed_sockets: list[tuple[TypeKind, Asset, str | None]],
    base_t: Template,
) -> InstallBindings:
    """The base version's sockets bound as the install resolves them now."""
    resolved: dict[uuid.UUID, str | None] = {
        socket.source_id: socket.resolved for socket in sockets
    }
    for _kind, asset, name in removed_sockets:
        resolved[asset.source_id] = name
    entity_names = {
        asset.payload["name"]: resolved.get(asset.source_id) for asset in base_t.entity_types
    }

    def choice(asset: Asset) -> SocketChoice:
        name = resolved.get(asset.source_id)
        if asset.kind == "relationship type":
            ends = (asset.payload["from_entity_type"], asset.payload["to_entity_type"])
            if any(end in entity_names and entity_names[end] is None for end in ends):
                name = None
        return _resolved_choice(name)

    return InstallBindings(
        entity_types={asset.payload["name"]: choice(asset) for asset in base_t.entity_types},
        relationship_types={
            asset.payload["name"]: choice(asset) for asset in base_t.relationship_types
        },
    )


def choices_after(
    install: AppTemplateInstall,
    sockets: list[Socket],
    bindings: Bindings,
    fresh: list[Asset],
) -> dict[str, dict[str, dict[str, Any]]]:
    """The install's answers after the update: each kept socket's original answer under its
    new name, and each new socket's answer."""
    answered = bindings.choices()
    resolved = {
        "entity_types": bindings.entity_types,
        "relationship_types": bindings.relationship_types,
    }
    out: dict[str, dict[str, dict[str, Any]]] = {"entity_types": {}, "relationship_types": {}}
    for socket in sockets:
        key = _SOCKET_KEYS[socket.kind]
        name = socket.new.payload["name"]
        original = install.bindings.get(key, {}).get(socket.base.payload["name"], {"skip": True})
        out[key][name] = {"skip": True} if resolved[key][name] is None else original
    for asset in fresh:
        key = _SOCKET_KEYS[asset.kind]
        out[key][asset.payload["name"]] = answered[key][asset.payload["name"]]
    return out
