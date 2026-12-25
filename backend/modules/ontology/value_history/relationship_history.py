"""The history of a relationship, or of one of its property values.

A relationship keeps when it was made and by what, and the interval it holds
for. Its property values keep one provenance row per writer: who or what
wrote the value and when, with a fingerprint of the value. A value replaced
since is therefore known to have changed, but only the value in force is
shown; the answer says so rather than inventing the earlier one.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ontology.provenance.values import value_fingerprint
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.assets import AssetKind
from backend.modules.lineage.asset_names import load_asset_names
from backend.modules.ontology.value_history.branch_lineage import (
    Lineage,
    inherited,
    lineage,
    unhooked,
)
from backend.modules.ontology.value_history.causes import Causes, MappingRuns, Viewer, people, utc
from backend.modules.ontology.value_history.property_history import MAX_RECORDED


def _source(
    session: Session, viewer: Viewer, kind: str | None, asset_id: uuid.UUID | None
) -> dict | None:
    if not kind or asset_id is None:
        return None
    try:
        asset_kind = AssetKind(kind)
    except ValueError:
        return {"kind": "asset", "asset_kind": kind, "id": None, "name": None}
    seen = viewer.sees(session, [(asset_kind, asset_id)])
    names = load_asset_names(session, list(seen)) if seen else {}
    return {
        "kind": "asset",
        "asset_kind": kind,
        "id": str(asset_id) if seen else None,
        "name": names.get((asset_kind, asset_id)),
    }


def _first_row(
    session: Session, relationship: EntityRelationship, record: Lineage
) -> EntityRelationship:
    """The row the relationship began as: Main's, when this is a branch's working copy."""

    origin = record.origins.get(relationship.id)
    if origin is None:
        return relationship
    Rel = EntityRelationship
    row = session.exec(
        unhooked(select(Rel).where(col(Rel.id) == origin, main_owned_clause(Rel)))
    ).first()
    return row or relationship


def _created_cause(
    session: Session, viewer: Viewer, relationship: EntityRelationship
) -> dict | None:
    created = utc(relationship.created_at)
    if relationship.source_asset_kind == AssetKind.TABULAR_ONTOLOGY_MAPPING.value and created:
        mapping_id = relationship.source_asset_id
        window = (
            MappingRuns(session, [mapping_id], created).at(mapping_id, created)
            if mapping_id
            else None
        )
        if window is not None:
            return Causes(session, viewer).mapping_run(window)
    return _source(session, viewer, relationship.source_asset_kind, relationship.source_asset_id)


def relationship_history(
    session: Session,
    viewer: Viewer,
    relationship: EntityRelationship,
    property_name: str | None,
    current: tuple[bool, Any],
) -> dict[str, Any]:
    record = lineage(session, "relationship", relationship.project_id, [relationship.id])
    first = _first_row(session, relationship, record)
    events: list[dict[str, Any]] = [
        {
            "at": utc(first.created_at),
            "kind": "created",
            "value": None,
            "value_known": False,
            "previous_value": None,
            "previous_known": False,
            "valid_from": utc(relationship.valid_from),
            "valid_to": utc(relationship.valid_to),
            "cause": _created_cause(session, viewer, first),
            "source": None,
            "note": None,
        }
    ]
    truncated: dict[str, int] = {}
    if property_name:
        Prov = OntologyPropertyProvenance
        where = (
            col(Prov.relationship_id).in_(record.ids),
            col(Prov.property_name) == property_name,
            inherited(
                Prov, record_column=Prov.relationship_id, time_column=Prov.created_at, record=record
            ),
        )
        total = session.exec(unhooked(select(func.count()).select_from(Prov).where(*where))).one()
        if total > MAX_RECORDED:
            truncated["write"] = total
        rows = session.exec(
            unhooked(
                select(Prov).where(*where).order_by(col(Prov.created_at).desc()).limit(MAX_RECORDED)
            )
        ).all()
        actors = [
            _uuid((row.emitter or {}).get("actor_id")) if isinstance(row.emitter, dict) else None
            for row in rows
        ]
        named = people(session, viewer, actors)
        known, value = current
        fingerprint = value_fingerprint(value) if known else None
        for row, actor in zip(rows, actors):
            in_force = row.status == "active" and row.value_fingerprint == fingerprint
            events.append(
                {
                    "at": utc(row.created_at),
                    "kind": "written",
                    "value": value if in_force else None,
                    "value_known": in_force,
                    "previous_value": None,
                    "previous_known": False,
                    "cause": {
                        "kind": "write",
                        "by": named.get(actor) if actor else None,
                        "source": _source(session, viewer, row.source_kind, row.source_id),
                        "replaced": row.status != "active",
                    },
                    "source": None,
                    "note": None,
                }
            )
    events.sort(key=lambda event: (event["at"] is not None, event["at"]), reverse=True)
    known, value = current
    return {
        "target": {
            "kind": AssetKind.RELATIONSHIP.value,
            "id": str(relationship.id),
            "property": property_name,
            "name": relationship.relationship_type,
        },
        "current": {"value": value, "known": known},
        "events": events,
        "sources": [],
        "next_cursor": None,
        "truncated": truncated,
        "withheld": False,
    }


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


__all__ = ["relationship_history"]
