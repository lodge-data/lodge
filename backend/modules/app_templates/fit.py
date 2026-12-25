"""Decide which template definitions fit the target project once sockets are bound.

An operation type, rule or pipeline fits when every entity type, relationship
type, state and property it names exists on the type its socket resolved to.
Only names the template's own types declare are checked: a property a
template definition reads without its type declaring it (a built-in field)
is not part of the template's schema, and the target treats it exactly as
the template did.

Content that cannot be rebound mechanically (function and agent task code and
prose, opaque step and adapter configuration) fits only when every socket it
names, as a whole identifier, is bound to a type of the same name or added.

Then dependencies settle: a definition that refers by id to a definition that
did not fit, or to a skipped socket, does not fit either, repeated until
nothing changes. The app and connectors always install; their references to a
definition that did not install are listed for the fit pass.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.modules.app_templates.bindings import Bindings
from backend.modules.app_templates.operation_refs import walk_operation
from backend.modules.app_templates.pipeline_refs import walk_pipeline, walk_rule
from backend.modules.app_templates.sockets import Ontology
from backend.modules.app_templates.walk import (
    ENTITY,
    PROPERTY,
    RELATIONSHIP,
    RELATIONSHIP_PROPERTY,
    STATE,
    Ref,
    Walk,
)
from backend.modules.projects.definition_copy.ids import uuids_in_value, walk_strings
from backend.modules.projects.definition_copy.readers import Asset
from backend.modules.projects.definition_copy.template import Template

#: Fields every kind carries that are a label, not a reference.
_LABEL_FIELDS = frozenset({"name", "display_name", "description"})


@dataclass
class Item:
    """One template definition after rebinding, with the names it is missing."""

    asset: Asset
    payload: dict[str, Any]
    missing: list[str] = field(default_factory=list)

    @property
    def fits(self) -> bool:
        return not self.missing


def rebind(asset: Asset, template: Ontology, bindings: Bindings) -> tuple[dict[str, Any], Walk]:
    """The definition with socket names replaced by their bindings, and what it names."""
    walk = Walk(
        template,
        rename_entity=lambda name: bindings.entity(name) or name,
        rename_relationship=lambda name: bindings.relationship(name) or name,
    )
    if asset.kind == "operation type":
        return walk_operation(asset.payload, walk), walk
    if asset.kind == "rule":
        return walk_rule(asset.payload, walk), walk
    if asset.kind == "pipeline":
        return walk_pipeline(asset.payload, walk), walk
    walk.keep_opaque(
        {key: value for key, value in asset.payload.items() if key not in _LABEL_FIELDS}
    )
    return dict(asset.payload), walk


def missing_names(walk: Walk, template: Ontology, bindings: Bindings) -> list[str]:
    """Every name the definition uses that the bound target types lack."""
    missing: list[str] = []
    for ref in walk.refs:
        problem = _ref_problem(ref, template, bindings)
        if problem is not None:
            missing.append(problem)
    missing.extend(opaque_problems(walk.opaque, template, bindings))
    return _unique(missing)


def _ref_problem(ref: Ref, template: Ontology, bindings: Bindings) -> str | None:
    resolved = bindings.resolved
    if ref.kind == ENTITY:
        return _type_problem(
            ENTITY, ref.name, bindings.entity_types, resolved.entity_types, bindings.entity
        )
    if ref.kind == RELATIONSHIP:
        return _type_problem(
            RELATIONSHIP,
            ref.name,
            bindings.relationship_types,
            resolved.relationship_types,
            bindings.relationship,
        )
    if ref.kind == RELATIONSHIP_PROPERTY:
        return _relationship_property_problem(ref, template, bindings)
    declared = _template_declares(ref, template)
    if not declared:
        return None
    if ref.owner is None:
        available = resolved.every_state() if ref.kind == STATE else resolved.every_property()
        return None if ref.name in available else f"{ref.kind} {ref.name} on any entity type"
    owner = bindings.entity(ref.owner)
    if owner is None:
        # The skipped socket itself is reported once, as an entity type.
        return f"{ENTITY} {ref.owner} (skipped)"
    available = resolved.states_of(owner) if ref.kind == STATE else resolved.properties_of(owner)
    return None if ref.name in available else f"{ref.kind} {ref.name} on {owner}"


def _type_problem(
    kind: str,
    name: str,
    sockets: dict[str, str | None],
    resolved: dict[str, Any],
    resolve: Callable[[str], str | None],
) -> str | None:
    if name in sockets and sockets[name] is None:
        return f"{kind} {name} (skipped)"
    bound = resolve(name)
    return None if bound in resolved else f"{kind} {bound}"


def _template_declares(ref: Ref, template: Ontology) -> bool:
    if ref.owner is None:
        names = template.every_state() if ref.kind == STATE else template.every_property()
    elif ref.kind == STATE:
        names = template.states_of(ref.owner)
    else:
        names = template.properties_of(ref.owner)
    return ref.name in names


def _relationship_property_problem(ref: Ref, template: Ontology, bindings: Bindings) -> str | None:
    if ref.owner is None:
        if ref.name not in template.every_relationship_property:
            return None
        if ref.name in bindings.resolved.every_relationship_property:
            return None
        return f"{PROPERTY} {ref.name} on any relationship type"
    template_link = template.relationship_types.get(ref.owner)
    if template_link is None or ref.name not in template_link.properties:
        return None
    bound = bindings.relationship(ref.owner)
    if bound is None:
        return f"{RELATIONSHIP} {ref.owner} (skipped)"
    link = bindings.resolved.relationship_types.get(bound)
    if link is not None and ref.name in link.properties:
        return None
    return f"{PROPERTY} {ref.name} on relationship type {bound}"


_WORD = re.compile(r"[A-Za-z0-9_]+")


def _named_in(name: str, texts: list[str], words: set[str]) -> bool:
    """``name`` appears in ``texts`` as a whole identifier."""
    if _WORD.fullmatch(name):
        return name in words
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
    return any(pattern.search(text) for text in texts)


def opaque_problems(opaque: list[Any], template: Ontology, bindings: Bindings) -> list[str]:
    """Sockets named in content that cannot be rebound, unless bound to their own name."""
    texts: list[str] = []
    for value in opaque:
        walk_strings(value, texts.append)
    if not texts:
        return []
    words = {word for text in texts for word in _WORD.findall(text)}
    problems: list[str] = []
    sockets = [
        (ENTITY, name, bindings.entity_types.get(name)) for name in template.entity_types
    ] + [
        (RELATIONSHIP, name, bindings.relationship_types.get(name))
        for name in template.relationship_types
    ]
    for kind, name, bound in sockets:
        if bound == name or not _named_in(name, texts, words):
            continue
        if bound is None:
            problems.append(f"{kind} {name} (skipped)")
        else:
            problems.append(
                f"{kind} {name}, named directly in content that cannot be rebound, "
                f"is bound to {bound}"
            )
    return problems


def check_items(template: Template, ontology: Ontology, bindings: Bindings) -> list[Item]:
    """Rebind and check every definition that may not fit, in install order."""
    items: list[Item] = []
    for asset in [
        *template.functions,
        *template.agent_tasks,
        *template.pipelines,
        *template.operation_types,
        *template.rules,
    ]:
        payload, walk = rebind(asset, ontology, bindings)
        items.append(Item(asset, payload, missing_names(walk, ontology, bindings)))
    return items


def settle_dependencies(
    items: list[Item], template: Template, bindings: Bindings
) -> dict[uuid.UUID, list[str]]:
    """Drop definitions whose id references did not install; repeat until stable.

    Returns, for the app and each connector (which always install), the
    template definitions they refer to that did not install.
    """
    by_id = {asset.source_id: asset for asset in template.all_assets()}
    template_ids = set(by_id)
    skipped_types = {
        asset.source_id: f"{ENTITY} {asset.payload['name']} (skipped)"
        for asset in template.entity_types
        if bindings.entity_types.get(asset.payload["name"]) is None
    } | {
        asset.source_id: f"{RELATIONSHIP} {asset.payload['name']} (skipped)"
        for asset in template.relationship_types
        if bindings.relationship_types.get(asset.payload["name"]) is None
    }
    fitting = {item.asset.source_id for item in items}
    deps = {
        item.asset.source_id: sorted(
            (uuids_in_value(item.payload) & template_ids) - {item.asset.source_id}, key=str
        )
        for item in items
    }
    for item in items:
        for dep in deps[item.asset.source_id]:
            if dep in skipped_types:
                item.missing.append(skipped_types[dep])
        item.missing = _unique(item.missing)
    installed = {item.asset.source_id for item in items if item.fits}
    changed = True
    while changed:
        changed = False
        for item in items:
            if item.asset.source_id not in installed:
                continue
            if any(dep in fitting and dep not in installed for dep in deps[item.asset.source_id]):
                installed.discard(item.asset.source_id)
                changed = True
    for item in items:
        for dep in deps[item.asset.source_id]:
            if dep in fitting and dep not in installed:
                item.missing.append(_not_installed(by_id[dep]))
        item.missing = _unique(item.missing)
    always = [*template.connectors, *template.apps]
    dropped: dict[uuid.UUID, list[str]] = {}
    for asset in always:
        refs = sorted(uuids_in_value(asset.payload) & template_ids, key=str)
        problems = [
            skipped_types[dep] if dep in skipped_types else _not_installed(by_id[dep])
            for dep in refs
            if dep in skipped_types or (dep in fitting and dep not in installed)
        ]
        if problems:
            dropped[asset.source_id] = _unique(problems)
    return dropped


def _not_installed(asset: Asset) -> str:
    return f"{asset.kind} {asset.label} (not installed)"


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
