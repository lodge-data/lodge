"""Canonical access filtering for graph fact proposals returned to a caller.

A proposal row stores the TRUE values (accepting one must write them), but the
payloads it carries are property values lifted from, or destined for, a governed
row: ``current_payload["properties"]`` is the existing edge's raw properties,
``proposed_payload["properties"]`` is what would replace them, and a profile
proposal carries ``proposed_value`` / ``current_value`` for one named entity
property. Every response that emits those values therefore applies the caller's
access to the rows the proposal addresses, exactly as the record readers do.

The addressed rows are resolved from:

* ``relationship_id`` on the proposal, and ``relationship_id`` inside its
  current/accepted payloads (the edge it replaced or created);
* for a relationship proposal that names none of those, the existing edge between
  the same endpoints with the same type that the caller can read;
* ``target_entity_id`` for a profile proposal, and ``entity_id`` in its accepted
  payload.

For each addressed row, in one batch per kind:

1. **Record access.** A row the caller cannot read (row-level security) withholds
   every property value in the proposal. A row that no longer exists looks the
   same to a governed reader, so it is withheld too: the check fails closed.
2. **Protected values.** A readable row whose protected value the caller is not
   cleared for has each payload property checked against its requirements
   (``lodge_admitted_tuple_evidence``); values the caller may not read are
   withheld. Only rows the database reports as carrying such a value are
   checked per property.
3. **Operations.** A non-read ``operation`` (``"agent"`` for any surface that
   renders for a model) and every public read also withhold the fields, or the
   whole row, that operation refuses.

A withheld value is absent from the payload (and ``None`` for the profile value
fields), never a placeholder. The stored rows are never modified.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import text, tuple_
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.graph_facts.serialization import proposal_to_dict
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_tuple_evidence,
)
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation

_PAYLOAD_FIELDS = ("proposed_payload", "current_payload", "accepted_payload")
_INSUFFICIENT_PRIVILEGE = "42501"
_TABLES = {AssetKind.RELATIONSHIP: "entity_relationships", AssetKind.ENTITY: "entities"}
_HIDDEN_PROPERTY_PROBES = {
    AssetKind.RELATIONSHIP: "lodge_property_hidden_relationships()",
    AssetKind.ENTITY: "lodge_property_hidden_entities()",
}


def _uuid_or_none(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _payload_ids(proposal: OntologyGraphFactProposal, key: str) -> list[uuid.UUID]:
    return [
        parsed
        for field in ("current_payload", "accepted_payload")
        if (parsed := _uuid_or_none((getattr(proposal, field) or {}).get(key))) is not None
    ]


def _existing_edges_for_unaddressed(
    session: Session, proposals: Sequence[OntologyGraphFactProposal]
) -> dict[tuple[uuid.UUID, uuid.UUID, str], list[uuid.UUID]]:
    """Readable edge ids keyed by (from, to, type), for proposals that name no edge."""
    wanted = {
        (p.from_entity_id, p.to_entity_id, p.relationship_type)
        for p in proposals
        if p.fact_kind == GRAPH_FACT_KIND_RELATIONSHIP
        and p.relationship_id is None
        and not _payload_ids(p, "relationship_id")
        and p.from_entity_id is not None
        and p.to_entity_id is not None
        and p.relationship_type
    }
    if not wanted:
        return {}
    rows = session.exec(
        select(
            col(EntityRelationship.id),
            col(EntityRelationship.from_entity_id),
            col(EntityRelationship.to_entity_id),
            col(EntityRelationship.relationship_type),
        ).where(
            tuple_(
                col(EntityRelationship.from_entity_id),
                col(EntityRelationship.to_entity_id),
                col(EntityRelationship.relationship_type),
            ).in_(list(wanted))
        )
    ).all()
    out: dict[tuple[uuid.UUID, uuid.UUID, str], list[uuid.UUID]] = {}
    for edge_id, from_id, to_id, rel_type in rows:
        out.setdefault((from_id, to_id, rel_type), []).append(edge_id)
    return out


def _target_ids(
    proposal: OntologyGraphFactProposal,
    edges: Mapping[tuple[uuid.UUID, uuid.UUID, str], list[uuid.UUID]],
) -> tuple[list[uuid.UUID], AssetKind]:
    """The governed row ids a proposal addresses, and their kind."""
    if proposal.fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
        ids = _payload_ids(proposal, "relationship_id")
        if proposal.relationship_id is not None:
            ids.append(proposal.relationship_id)
        if not ids and proposal.relationship_type:
            ids = list(
                edges.get(
                    (proposal.from_entity_id, proposal.to_entity_id, proposal.relationship_type),  # type: ignore[arg-type]
                    [],
                )
            )
        return ids, AssetKind.RELATIONSHIP
    ids = _payload_ids(proposal, "entity_id")
    if proposal.target_entity_id is not None:
        ids.append(proposal.target_entity_id)
    return ids, AssetKind.ENTITY


def _property_names(body: Mapping[str, Any], profile_property: str | None) -> set[str]:
    names: set[str] = set()
    for field in _PAYLOAD_FIELDS:
        payload = body.get(field)
        if not isinstance(payload, Mapping):
            continue
        nested = payload.get("properties")
        if isinstance(nested, Mapping):
            names.update(str(name) for name in nested)
        if profile_property is not None and profile_property in payload:
            names.add(profile_property)
    if profile_property is not None:
        names.add(profile_property)
    return names


class _Access:
    """What the caller may see of each addressed row, resolved for a whole response."""

    def __init__(
        self,
        session: Session,
        addressed: Sequence[tuple[list[uuid.UUID], AssetKind]],
        project_ids: Sequence[uuid.UUID],
        operation: AccessOperation,
    ) -> None:
        self._session = session
        self._readable: set[uuid.UUID] = set()
        self._partially_hidden: set[uuid.UUID] = set()
        self._project_of: dict[uuid.UUID, uuid.UUID] = {}
        self._denied: dict[uuid.UUID, frozenset[str]] = {}
        self._property_cache: dict[tuple[uuid.UUID, str], bool] = {}
        by_kind: dict[AssetKind, set[uuid.UUID]] = {}
        for (addressed_ids, kind), project_id in zip(addressed, project_ids, strict=True):
            by_kind.setdefault(kind, set()).update(addressed_ids)
            for target in addressed_ids:
                self._project_of[target] = project_id
        self._kind_of = {target: kind for kind, ids in by_kind.items() for target in ids}
        for kind, ids in by_kind.items():
            if not ids:
                continue
            visible = session.execute(
                text(
                    f"SELECT id FROM {_TABLES[kind]} WHERE id = ANY(CAST(:ids AS uuid[]))"  # noqa: S608
                ),
                {"ids": list(ids)},
            ).scalars()
            readable = set(visible)
            self._readable |= readable
            if readable:
                self._partially_hidden |= set(
                    session.execute(
                        text(
                            "SELECT candidate FROM unnest(CAST(:ids AS uuid[])) AS candidate "
                            f"WHERE candidate = ANY(ARRAY(SELECT {_HIDDEN_PROPERTY_PROBES[kind]}))"
                        ),
                        {"ids": list(readable)},
                    ).scalars()
                )
            if required_operations(operation):
                by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
                for target in readable:
                    by_project.setdefault(self._project_of[target], []).append(target)
                for project_id, targets in by_project.items():
                    self._denied.update(
                        operation_denials(session, project_id, kind, targets, operation)
                    )

    def row_withheld(self, target: uuid.UUID) -> bool:
        return target not in self._readable or "" in self._denied.get(target, frozenset())

    def property_withheld(self, target: uuid.UUID, name: str) -> bool:
        if self.row_withheld(target) or name in self._denied.get(target, frozenset()):
            return True
        if target not in self._partially_hidden:
            return False
        key = (target, name)
        if key not in self._property_cache:
            self._property_cache[key] = not self._can_read_property(target, name)
        return self._property_cache[key]

    def _can_read_property(self, target: uuid.UUID, name: str) -> bool:
        try:
            with self._session.begin_nested():
                admitted_tuple_evidence(
                    self._session,
                    self._project_of[target],
                    self._kind_of[target],
                    target,
                    "read",
                    properties=[name],
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) != _INSUFFICIENT_PRIVILEGE:
                raise
            return False
        return True


def _filter_payload(
    payload: Any,
    *,
    withheld: Any,
    profile_property: str | None,
) -> Any:
    """Remove withheld property values from one payload dict.

    Values live under ``properties``. For a profile proposal the admin create
    route accepts a free-form payload, so a top-level key equal to the proposal's
    property name is a property value too. Other keys (ids, valid-time bounds)
    are not property values and are left alone.
    """
    if not isinstance(payload, Mapping):
        return payload
    out = dict(payload)
    if profile_property is not None and profile_property in out and withheld(profile_property):
        del out[profile_property]
    nested = out.get("properties")
    if isinstance(nested, Mapping):
        out["properties"] = {name: value for name, value in nested.items() if not withheld(name)}
    return out


def proposals_to_redacted_dicts(
    session: Session,
    proposals: Iterable[OntologyGraphFactProposal],
    *,
    operation: AccessOperation = "read",
) -> list[dict[str, Any]]:
    """Serialize proposals for the session's principal with withheld values removed.

    ``session`` must be the caller's governed session: record and protected-value
    access are decided by row-level security as that principal. Use
    ``operation="agent"`` for any surface that renders for a model.
    """
    rows = list(proposals)
    if not rows:
        return []
    edges = _existing_edges_for_unaddressed(session, rows)
    addressed = [_target_ids(row, edges) for row in rows]
    access = _Access(session, addressed, [row.project_id for row in rows], operation)

    out: list[dict[str, Any]] = []
    for row, (ids, _kind) in zip(rows, addressed, strict=True):
        body = proposal_to_dict(row)
        profile_property = (
            row.property_name if row.fact_kind != GRAPH_FACT_KIND_RELATIONSHIP else None
        )
        withheld_names = {
            name
            for name in _property_names(body, profile_property)
            if any(access.property_withheld(target, name) for target in ids)
        }

        def withheld(name: str, _names: set[str] = withheld_names) -> bool:
            return name in _names

        for field in _PAYLOAD_FIELDS:
            body[field] = _filter_payload(
                body[field], withheld=withheld, profile_property=profile_property
            )
        if profile_property is not None and withheld(profile_property):
            body["proposed_value"] = None
            body["current_value"] = None
        out.append(body)
    return out


__all__ = ["proposals_to_redacted_dicts"]
