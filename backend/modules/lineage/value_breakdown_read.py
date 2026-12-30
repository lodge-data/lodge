"""Read a derived value's contributors as the viewer may see them.

Every piece goes through the reads Lodge's own record surfaces use, on the
caller's governed session:

* each id resolves like a single record read (``answer_refs``, ``listed=False``:
  row-level security, merge redirects, tombstones, archived records included);
* records render through ``render_entities`` / ``render_relationships``, which
  drop whole records the read operation refuses, and every field
  ``withheld_fields`` names is removed before anything is grouped;
* a workflow status is shown only when ``withheld_disclosure_ids`` allows it;
* linked records come from the governed relationship window, which omits
  relationships and endpoints the caller may not read.

An id that is not readable is counted as hidden and contributes nothing else,
so no total, group or count can be used to infer a hidden value.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    visible_scoped_rows_by_id,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.modules.assets import AssetKind
from backend.modules.lineage.value_breakdown import Contributor, Population, Related
from backend.modules.lineage.value_breakdown_values import humanize
from backend.modules.ontology.entity_visibility import entities_by_id
from backend.modules.ontology.operations.merged_object_state import effective_state_rows
from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    initial_state_for_type,
    state_display_name_for_type,
)
from backend.modules.ontology.operations.protected_values import withheld_disclosure_ids
from backend.modules.ontology.property_values.definitions import property_definitions_for_project
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_type_windows_for_entities,
)
from backend.modules.ontology.record_rendering import render_entities, render_relationships
from backend.modules.permissions.data_access.record_admission import hidden_ids, withheld_fields

#: Ids loaded per statement, so a value with tens of thousands of inputs
#: never binds one enormous array.
_CHUNK = 5_000


@dataclass
class ReadContributors:
    """The readable contributors of one or more projects, and what was not shown."""

    contributors: list[Contributor] = field(default_factory=list)
    hidden: int = 0
    deleted: int = 0
    #: Ref property -> readable contributors whose value of it is withheld.
    withheld_values: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    value_types: dict[str, str] = field(default_factory=dict)
    property_labels: dict[str, str] = field(default_factory=dict)
    related_labels: dict[str, str] = field(default_factory=dict)

    def extend(self, other: "ReadContributors") -> None:
        self.contributors += other.contributors
        self.hidden += other.hidden
        self.deleted += other.deleted
        for name, count in other.withheld_values.items():
            self.withheld_values[name] += count
        for name, value in other.value_types.items():
            self.value_types.setdefault(name, value)
        for name, value in other.property_labels.items():
            self.property_labels.setdefault(name, value)
        for name, value in other.related_labels.items():
            self.related_labels.setdefault(name, value)

    def population(self) -> Population:
        return Population(
            contributors=self.contributors,
            value_types=self.value_types,
            property_labels=self.property_labels,
            related_labels=self.related_labels,
            withheld_values=dict(self.withheld_values),
        )


def _chunks(ids: Sequence[uuid.UUID]) -> Iterable[Sequence[uuid.UUID]]:
    for start in range(0, len(ids), _CHUNK):
        yield ids[start : start + _CHUNK]


def _types(
    session: Session, tenant_id: uuid.UUID | None, project_id: uuid.UUID, names: Iterable[str]
) -> dict[str, EntityTypeDefinition]:
    out: dict[str, EntityTypeDefinition] = {}
    for name in set(names):
        definition = active_entity_type_named(
            session, tenant_id=tenant_id, project_id=project_id, name=name
        )
        if definition is not None:
            out[name] = definition
    return out


def _states(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
) -> tuple[dict[uuid.UUID, OntologyObjectState], set[uuid.UUID]]:
    """Each operational record's state row, and the records whose state is withheld."""

    rows = effective_state_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        row_scope=lambda stmt: stmt.where(branch_scope_clause(OntologyObjectState)),
    )
    # An inherited state is also withheld when the member that holds it is.
    withheld = withheld_disclosure_ids(
        session,
        project_id,
        AssetKind.ENTITY,
        list(dict.fromkeys([*entity_ids, *(row.entity_id for row in rows.values())])),
    )
    return rows, withheld


def _related(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    released_types: frozenset[str] | None,
) -> tuple[dict[uuid.UUID, dict[str, Related]], dict[str, set[str]]]:
    """The one record each entity links to per relationship type, and the linked types.

    With ``released_types``, a linked record of any other type is left out.
    """

    windows = relationship_read_model_type_windows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        limit_per_type=2,
        type_limits={},
    )
    related: dict[uuid.UUID, dict[str, Related]] = {}
    linked_types: dict[str, set[str]] = defaultdict(set)
    for entity_id, (rows, totals) in windows.items():
        by_type: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            if row.get("entity_id") and row.get("relationship_type"):
                by_type[row["relationship_type"]].append(row)
        links: dict[str, Related] = {}
        for relationship_type, typed in by_type.items():
            if len(typed) == 1 and totals.get(relationship_type, 1) == 1:
                row = typed[0]
                if released_types is not None and row.get("entity_type") not in released_types:
                    continue
                links[relationship_type] = Related(
                    uuid.UUID(str(row["entity_id"])), row.get("entity_name")
                )
                if row.get("entity_type"):
                    linked_types[relationship_type].add(str(row["entity_type"]))
        related[entity_id] = links
    return related, linked_types


def _related_labels(
    session: Session,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    linked_types: Mapping[str, set[str]],
) -> dict[str, str]:
    """Each relationship dimension named for the records it links to.

    Two relationship types linking the same kind of record are told apart by
    the relationship's own name.
    """

    definitions = _types(
        session, tenant_id, project_id, {t for types in linked_types.values() for t in types}
    )
    names: dict[str, str] = {}
    for relationship, types in linked_types.items():
        if len(types) == 1:
            only = next(iter(types))
            names[relationship] = (
                definitions[only].display_name if only in definitions else humanize(only)
            )
        else:
            names[relationship] = humanize(relationship)
    counts: dict[str, int] = defaultdict(int)
    for label in names.values():
        counts[label] += 1
    return {
        relationship: f"{label} ({humanize(relationship).lower()})" if counts[label] > 1 else label
        for relationship, label in names.items()
    }


def _readable_properties(
    properties: Mapping[str, object], withheld: frozenset[str]
) -> dict[str, object]:
    return {name: value for name, value in properties.items() if name not in withheld}


def read_entities(
    session: Session,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
    ref_properties: Mapping[uuid.UUID, Sequence[str]],
    released_types: frozenset[str] | None = None,
) -> ReadContributors:
    """The readable contributors among ``entity_ids`` in ``project_id``.

    ``released_types`` limits the linked records they are grouped by; ``None`` is every type.
    """

    out = ReadContributors()
    if not entity_ids:
        return out
    # Imported here: the ontology API package mounts the route that calls this
    # module, so a module-level import would be circular.
    from backend.api.ontology.entity_ref_reads import answer_refs

    tenant_id = project_tenant_id(session, project_id)
    answers = answer_refs(
        session, project_id=project_id, tenant_id=tenant_id, entity_ids=entity_ids, listed=False
    )
    targets: list[uuid.UUID] = []
    requested_for: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for answer in answers:
        if answer.status in ("live", "redirect") and answer.entity_id is not None:
            if answer.entity_id not in requested_for:
                targets.append(answer.entity_id)
            requested_for[answer.entity_id].append(answer.requested_id)
        elif answer.status == "tombstone":
            out.deleted += 1
        else:
            out.hidden += 1
    rendered: dict[uuid.UUID, dict] = {}
    withheld: dict[uuid.UUID, frozenset[str]] = {}
    for chunk in _chunks(targets):
        for row in render_entities(session, project_id, entities_by_id(session, list(chunk))):
            rendered[uuid.UUID(str(row["id"]))] = row
        withheld.update(withheld_fields(session, project_id, AssetKind.ENTITY, list(chunk), "read"))
    # A record the read operation refuses as a whole is hidden, once per id that named it.
    out.hidden += sum(len(requested_for[target]) for target in targets if target not in rendered)
    readable = [target for target in targets if target in rendered]
    types = _types(
        session, tenant_id, project_id, (rendered[t].get("entity_type") or "" for t in readable)
    )
    operational = [
        t
        for t in readable
        if (d := types.get(rendered[t].get("entity_type") or ""))
        and d.stratum == STRATUM_OPERATIONAL
    ]
    states, states_withheld = (
        _states(session, project_id, tenant_id, operational) if operational else ({}, set())
    )
    related, linked_types = _related(session, project_id, tenant_id, readable, released_types)
    values_withheld = withheld_disclosure_ids(session, project_id, AssetKind.ENTITY, readable)
    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    out.value_types = {name: definition.value_type for name, definition in definitions.items()}
    out.related_labels = _related_labels(session, tenant_id, project_id, linked_types)
    for target in readable:
        row = rendered[target]
        hidden_fields = withheld.get(target, frozenset())
        type_name = row.get("entity_type") or ""
        definition = types.get(type_name)
        state = state_label = None
        if definition is not None and definition.stratum == STRATUM_OPERATIONAL:
            state_row = states.get(target)
            if target not in states_withheld and (
                state_row is None or state_row.entity_id not in states_withheld
            ):
                state = state_row.state if state_row else initial_state_for_type(definition)
                state_label = state_display_name_for_type(definition, state)
        properties = _readable_properties(row.get("properties") or {}, hidden_fields)
        # A protected value the viewer is not cleared for is simply absent from
        # the rendered row, so an absent read property on a record that
        # withholds something is counted as withheld, never as empty.
        read_here = tuple(
            dict.fromkeys(
                p for requested in requested_for[target] for p in ref_properties.get(requested, ())
            )
        )
        for prop in read_here:
            if prop in hidden_fields or (target in values_withheld and prop not in properties):
                out.withheld_values[prop] += 1
        out.contributors.append(
            Contributor(
                id=target,
                kind="entity",
                name=None if "canonical_name" in hidden_fields else row.get("canonical_name"),
                type=type_name,
                type_label=definition.display_name if definition else humanize(type_name),
                state=state,
                state_label=state_label,
                properties=properties,
                related=related.get(target, {}),
                read=read_here,
            )
        )
    _label_properties(session, tenant_id, project_id, out)
    return out


def _label_properties(
    session: Session, tenant_id: uuid.UUID | None, project_id: uuid.UUID, out: ReadContributors
) -> None:
    """Display names the ontology declares for the contributors' properties."""

    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition

    names = {name for c in out.contributors for name in c.properties}
    if not names:
        return
    stmt = (
        select(col(OntologyPropertyDefinition.name), col(OntologyPropertyDefinition.display_name))
        .where(col(OntologyPropertyDefinition.project_id) == project_id)
        .where(col(OntologyPropertyDefinition.name).in_(sorted(names)))
        .where(col(OntologyPropertyDefinition.deprecated_at).is_(None))
    )
    stmt = (
        stmt.where(col(OntologyPropertyDefinition.tenant_id).is_(None))
        if tenant_id is None
        else stmt.where(col(OntologyPropertyDefinition.tenant_id) == tenant_id)
    )
    for name, display_name in session.execute(stmt):
        if display_name:
            out.property_labels[name] = display_name


def _visible_relationships(
    session: Session, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, EntityRelationship]:
    """The relationships among ``ids`` visible on the current branch, keyed by the id asked for.

    On a branch, an id whose relationship has a working copy maps to that copy.
    """

    found: dict[uuid.UUID, EntityRelationship] = {}
    for chunk in _chunks(ids):
        found.update(visible_scoped_rows_by_id(session, EntityRelationship, list(chunk)))
    return found


def read_relationships(
    session: Session,
    project_id: uuid.UUID,
    relationship_ids: Sequence[uuid.UUID],
    ref_properties: Mapping[uuid.UUID, Sequence[str]],
) -> ReadContributors:
    """The readable relationships among ``relationship_ids`` in ``project_id``."""

    out = ReadContributors()
    if not relationship_ids:
        return out
    unique = list(dict.fromkeys(relationship_ids))
    visible = {
        asked: row
        for asked, row in _visible_relationships(session, unique).items()
        if row.project_id == project_id
    }
    asked_for = {row.id: asked for asked, row in visible.items()}
    rows = list(visible.values())
    rendered = {
        uuid.UUID(str(item["id"])): item for item in render_relationships(session, project_id, rows)
    }
    out.hidden += len(unique) - len(rendered)
    withheld = withheld_fields(session, project_id, AssetKind.RELATIONSHIP, list(rendered), "read")
    endpoints = list(
        {
            uuid.UUID(str(item[side]))
            for item in rendered.values()
            for side in ("from_entity_id", "to_entity_id")
            if item.get(side)
        }
    )
    unreadable = hidden_ids(session, project_id, AssetKind.ENTITY, endpoints, "read")
    names = {
        entity.id: entity.canonical_name
        for entity in entities_by_id(session, [e for e in endpoints if e not in unreadable])
    }
    for relationship_id, item in rendered.items():
        hidden_fields = withheld.get(relationship_id, frozenset())
        source = (
            names.get(uuid.UUID(str(item["from_entity_id"])))
            if item.get("from_entity_id")
            else None
        )
        target = (
            names.get(uuid.UUID(str(item["to_entity_id"]))) if item.get("to_entity_id") else None
        )
        type_name = item.get("relationship_type") or ""
        out.contributors.append(
            Contributor(
                id=relationship_id,
                kind="relationship",
                name=f"{source} → {target}" if source and target else None,
                type=type_name,
                type_label=humanize(type_name),
                state=None,
                state_label=None,
                properties=_readable_properties(item.get("properties") or {}, hidden_fields),
                read=tuple(ref_properties.get(asked_for.get(relationship_id, relationship_id), ())),
            )
        )
    return out


__all__ = ["ReadContributors", "read_entities", "read_relationships"]
