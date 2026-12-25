"""The schema-refinement proposal data model.

A :class:`RefinementProposal` is the reviewable artifact the refiner
produces for one project. It is a *categorical* structure: every item
carries a disposition (a category) and a plain-language ``rationale``,
never a numeric confidence score. The operator reviews it, edits it, and
approves the subset they want applied.

Two kinds of items:

* :class:`EntityTypeProposal` — one existing entity type, dispositioned into a
  schema layer (``world`` / ``operational``) or demoted to an attribute on another type
  (``demote_to_attribute``). A ``world`` type may also declare a rigid
  ``parent_type`` (subtype-of) — the only disposition that participates
  in the subtype DAG.
* :class:`RelationshipConsolidation` — deprecate one relationship type,
  optionally folding its surface in as a ``predicate_alias`` on a
  canonical survivor.

The dataclasses are the in-process contract; :meth:`to_dict` /
:func:`entity_type_from_mapping` bridge to/from the wire JSON the LLM
returns and the API accepts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from backend.models.knowledge.entity_type_definitions import (
    STRATA,
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
)

# Dispositions. The first two map 1:1 onto the schema layers; the third
# retires a type into an attribute on another type. Kept aligned with the
# model's ``STRATA`` by construction so a new layer can't drift out of
# sync with the refiner's vocabulary.
DISPOSITION_WORLD = STRATUM_WORLD
DISPOSITION_OPERATIONAL = STRATUM_OPERATIONAL
DISPOSITION_DEMOTE = "demote_to_attribute"

# Dispositions that place a type in a layer (value == the persisted stratum name).
STRATUM_DISPOSITIONS: frozenset[str] = frozenset(STRATA)
DISPOSITIONS: frozenset[str] = STRATUM_DISPOSITIONS | {DISPOSITION_DEMOTE}


class ProposalShapeError(ValueError):
    """Raised when a raw mapping can't be coerced into a proposal item.

    Distinct from semantic validation (:mod:`validation`): this is a
    *shape* failure (missing key, wrong type), caught while parsing an
    LLM response or an API body. The message names the exact offending
    field so the operator-facing reason is actionable.
    """


@dataclass(frozen=True)
class EntityTypeProposal:
    """A disposition for one existing entity type.

    ``disposition`` is the category. For layer dispositions,
    :attr:`stratum` is the disposition itself and ``parent_type`` is only
    meaningful under ``world`` (a rigid subtype-of edge; ``None`` = a root
    of the DAG). For ``demote_to_attribute``, ``attribute_on`` /
    ``attribute_name`` name the target type and the attribute the role
    becomes, and ``implies_relationship`` records whether the role also
    implies a relationship the operator may want to model.
    """

    name: str
    disposition: str
    rationale: str
    parent_type: Optional[str] = None
    attribute_on: Optional[str] = None
    attribute_name: Optional[str] = None
    implies_relationship: bool = False

    @property
    def stratum(self) -> Optional[str]:
        """The target layer's persisted stratum value, or ``None`` for a demotion."""
        return self.disposition if self.disposition in STRATUM_DISPOSITIONS else None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "disposition": self.disposition,
            "rationale": self.rationale,
        }
        if self.disposition == DISPOSITION_WORLD:
            data["parent_type"] = self.parent_type
            data["stratum"] = STRATUM_WORLD
        elif self.disposition in STRATUM_DISPOSITIONS:
            data["stratum"] = self.disposition
        else:  # demote_to_attribute
            data["attribute_on"] = self.attribute_on
            data["attribute_name"] = self.attribute_name
            data["implies_relationship"] = self.implies_relationship
        return data


@dataclass(frozen=True)
class RelationshipConsolidation:
    """Retire ``deprecate`` in favour of ``into``.

    When ``as_alias`` is true, ``deprecate`` is folded in as a
    ``predicate_alias`` on ``into`` so ingest still canonicalizes the old
    surface. When false, the surface is dropped outright (the survivor is
    itself being retired, or the two never co-referred).
    """

    deprecate: str
    into: str
    as_alias: bool
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "deprecate": self.deprecate,
            "into": self.into,
            "as_alias": self.as_alias,
            "rationale": self.rationale,
        }


@dataclass
class RefinementProposal:
    """The full reviewable proposal for one project.

    ``fallback_reason`` is set (and the item lists empty) when the refiner
    could not produce a proposal — no configured LLM, an SSRF-rejected
    base URL, a non-JSON model response. The API returns it verbatim so
    the UI can render "AI unavailable: <reason>" instead of a blank panel.
    """

    entity_types: list[EntityTypeProposal] = field(default_factory=list)
    relationship_consolidations: list[RelationshipConsolidation] = field(
        default_factory=list
    )
    fallback_reason: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_types": [item.to_dict() for item in self.entity_types],
            "relationship_consolidations": [
                item.to_dict() for item in self.relationship_consolidations
            ],
            "fallback_reason": self.fallback_reason,
        }


def _require_str(mapping: dict[str, Any], key: str, *, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProposalShapeError(f"{context}: {key!r} must be a non-empty string")
    return value.strip()


def _optional_str(mapping: dict[str, Any], key: str, *, context: str) -> Optional[str]:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProposalShapeError(
            f"{context}: {key!r} must be a non-empty string or null"
        )
    return value.strip()


def entity_type_from_mapping(raw: Any) -> EntityTypeProposal:
    """Coerce one raw entity-type item into an :class:`EntityTypeProposal`.

    Raises :class:`ProposalShapeError` on any shape violation. Used by both
    the LLM-response parser and the API adapter so a single strict shape
    contract governs every entry point.
    """
    if not isinstance(raw, dict):
        raise ProposalShapeError("entity_types item must be an object")
    name = _require_str(raw, "name", context="entity_types item")
    context = f"entity_types[{name!r}]"
    disposition = _require_str(raw, "disposition", context=context)
    if disposition not in DISPOSITIONS:
        raise ProposalShapeError(
            f"{context}: disposition {disposition!r} must be one of "
            f"{sorted(DISPOSITIONS)!r}"
        )
    rationale = _require_str(raw, "rationale", context=context)

    if disposition == DISPOSITION_DEMOTE:
        attribute_on = _require_str(raw, "attribute_on", context=context)
        attribute_name = _require_str(raw, "attribute_name", context=context)
        implies = raw.get("implies_relationship", False)
        if not isinstance(implies, bool):
            raise ProposalShapeError(
                f"{context}: 'implies_relationship' must be a boolean"
            )
        return EntityTypeProposal(
            name=name,
            disposition=disposition,
            rationale=rationale,
            attribute_on=attribute_on,
            attribute_name=attribute_name,
            implies_relationship=implies,
        )

    parent_type: Optional[str] = None
    if disposition == DISPOSITION_WORLD:
        parent_type = _optional_str(raw, "parent_type", context=context)
    return EntityTypeProposal(
        name=name,
        disposition=disposition,
        rationale=rationale,
        parent_type=parent_type,
    )


def relationship_consolidation_from_mapping(raw: Any) -> RelationshipConsolidation:
    """Coerce one raw consolidation item. Raises :class:`ProposalShapeError`."""
    if not isinstance(raw, dict):
        raise ProposalShapeError("relationship_consolidations item must be an object")
    deprecate = _require_str(
        raw, "deprecate", context="relationship_consolidations item"
    )
    context = f"relationship_consolidations[{deprecate!r}]"
    into = _require_str(raw, "into", context=context)
    as_alias = raw.get("as_alias", True)
    if not isinstance(as_alias, bool):
        raise ProposalShapeError(f"{context}: 'as_alias' must be a boolean")
    rationale = _require_str(raw, "rationale", context=context)
    return RelationshipConsolidation(
        deprecate=deprecate,
        into=into,
        as_alias=as_alias,
        rationale=rationale,
    )


def proposal_from_mapping(raw: Any) -> RefinementProposal:
    """Coerce a full raw mapping into a :class:`RefinementProposal`.

    Raises :class:`ProposalShapeError` on shape violations. Semantic
    validity (parents exist, no cycles, strata consistent) is a separate
    concern handled by :mod:`validation`.
    """
    if not isinstance(raw, dict):
        raise ProposalShapeError("proposal must be an object")
    raw_entity_types = raw.get("entity_types", [])
    if not isinstance(raw_entity_types, list):
        raise ProposalShapeError("'entity_types' must be a list")
    raw_consolidations = raw.get("relationship_consolidations", [])
    if not isinstance(raw_consolidations, list):
        raise ProposalShapeError("'relationship_consolidations' must be a list")
    return RefinementProposal(
        entity_types=[entity_type_from_mapping(item) for item in raw_entity_types],
        relationship_consolidations=[
            relationship_consolidation_from_mapping(item)
            for item in raw_consolidations
        ],
    )


__all__ = [
    "DISPOSITIONS",
    "DISPOSITION_DEMOTE",
    "DISPOSITION_OPERATIONAL",
    "DISPOSITION_WORLD",
    "STRATUM_DISPOSITIONS",
    "EntityTypeProposal",
    "ProposalShapeError",
    "RefinementProposal",
    "RelationshipConsolidation",
    "entity_type_from_mapping",
    "proposal_from_mapping",
    "relationship_consolidation_from_mapping",
]
