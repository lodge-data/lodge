"""Prompt rendering for the schema refiner.

The prompt encodes the rigidity / two-layer / facet philosophy the LLM
must apply, then asks for a STRICT JSON proposal over *this* project's
types. The philosophy text is the load-bearing part: it is the operator's
schema doctrine expressed once, so any project's types get classified the
same way the hand-written diocese pass classified the diocese.
"""

from __future__ import annotations

import json

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)

# Cap the per-type property list in the prompt: the LLM classifies by the
# type's identity, not its full attribute schema, so a few representative
# property names are plenty and keep wide types under the token budget.
_MAX_PROPERTIES_IN_PROMPT = 12


_PHILOSOPHY = """\
You are a schema architect refining an operator's knowledge-graph ontology.
Apply the following doctrine precisely. It has three parts: RIGIDITY, the
TWO SCHEMA LAYERS, and FACETS. Every decision must be justified by it.

RIGIDITY (OntoClean).
A type is RIGID if an entity cannot stop instantiating that type without
becoming a different entity. A type is ANTI-RIGID if it is a role, permission,
status, assignment, or phase an entity can gain and lose while remaining the
same entity. The test is: "could the same entity stop being this type while
keeping its identity?" If YES, the classification is anti-rigid -> model it as
an ATTRIBUTE, RELATIONSHIP, lifecycle STATE, or operational object, NEVER as a
world subtype. If NO, it is a rigid-type candidate. ONLY rigid world types
belong in the parent_type DAG.

Examples:
- Rigid-type candidates: person, legal organization, physical location,
  physical artifact, authored document.
- Anti-rigid classifications: employee, reviewer, applicant, customer, owner,
  pending item, contacted target.

THE TWO SCHEMA LAYERS.
Every retained type is placed in exactly one layer:
- world: objective, shared, real-world entities that would be THE SAME for any
  operator working over the same domain. World entities get resolved
  (deduplicated) across sources. Examples: person, company, facility, place,
  publication, physical item.
- operational: process objects PRIVATE to this operator's workflow -- work
  items, approvals, runs, drafts, tickets. They are never resolved; they
  exist only inside this operator's process.
The placement test is one sentence: "would two different operators working the
same domain SHARE this entity?" If they would share it, it is world. If it is
private to one operator's process, it is operational.
Do not create schema layers for users, service accounts, source records,
citations, or provenance records. Users and service accounts live on audit and
operation runs; source support is handled by provenance, citations, lineage,
and source assets.

FACETS.
If a concept is really one facet of an entity that already exists -- one aspect,
channel, part, location, representation, or context -- do NOT mint a duplicate
type for the facet. Model it as a RELATIONSHIP or property, or fold it in. A
facet is not usually a type. Examples: billing address, contact method, display
name, membership, territory, primary image, external identifier.

CATEGORICAL, NO SCORES.
Every decision is a category plus a plain-language rationale. Do NOT emit
confidence numbers, probabilities, or scores of any kind.
"""


_OUTPUT_CONTRACT = """\
Return ONLY a single JSON object, no prose, with exactly these keys:

{
  "entity_types": [
    // one entry PER existing entity type listed below. Choose a disposition:
    //
    // world / operational -- a retained type placed in that layer. For "world"
    //   you MAY also give "parent_type": the name of a
    //   more general rigid world type it is a subtype of (or null for a root).
    //   A parent must itself be a "world" type and must not create a cycle.
    //
    // demote_to_attribute -- an ANTI-RIGID role/phase, duplicate source record,
    //   actor-like system/user concept, or facet. Give "attribute_on"
    //   (the existing rigid type the role attaches to, e.g. "person"),
    //   "attribute_name" (snake_case, e.g. "role_title"), and
    //   "implies_relationship" (true if the role also implies a relationship
    //   the operator may want).
    //
    // every entry needs a "rationale" -- one plain sentence citing the
    // doctrine (which test it passed and why).
    {
      "name": "<existing type name>",
      "disposition": "world|operational|demote_to_attribute",
      "parent_type": "<world-parent name or null>",   // world only, optional
      "attribute_on": "<type name>",                    // demote only
      "attribute_name": "<snake_case>",                 // demote only
      "implies_relationship": false,                     // demote only
      "rationale": "<one sentence grounded in the doctrine>"
    }
  ],
  "relationship_consolidations": [
    // OPTIONAL. When two relationship types are synonyms, deprecate one and
    // fold it into the canonical survivor.
    {
      "deprecate": "<relationship name to retire>",
      "into": "<canonical survivor name>",
      "as_alias": true,   // true: keep the retired surface as a predicate alias
      "rationale": "<one sentence>"
    }
  ]
}

Rules:
- Emit one entity_types entry for EVERY type listed, even if the disposition
  is "world" with no parent (a plain rigid world entity).
- Only reference type names that appear in the lists below. Do not invent
  types. parent_type and attribute_on must both be existing type names.
- Never place an anti-rigid role, user/service-account concept, or source-record
  concept in a schema layer -- demote it or fold it into existing provenance or
  audit systems.
"""


def _properties_summary(row: EntityTypeDefinition) -> str:
    names = [
        str(prop.get("name"))
        for prop in (row.properties or [])
        if isinstance(prop, dict) and prop.get("name")
    ]
    if not names:
        return "(no properties)"
    shown = names[:_MAX_PROPERTIES_IN_PROMPT]
    suffix = "" if len(names) <= _MAX_PROPERTIES_IN_PROMPT else ", ..."
    return ", ".join(shown) + suffix


def _entity_type_line(row: EntityTypeDefinition) -> str:
    desc = (row.description or "").strip().replace("\n", " ")
    desc_part = f" -- {desc}" if desc else ""
    return (
        f"- {row.name} (display: {row.display_name}; "
        f"current stratum: {row.stratum}; "
        f"current parent: {row.parent_type or 'none'}; "
        f"properties: {_properties_summary(row)}){desc_part}"
    )


def _relationship_line(row: RelationshipTypeDefinition) -> str:
    aliases = list(row.predicate_aliases or [])
    alias_part = f"; aliases: {', '.join(aliases)}" if aliases else ""
    return (
        f"- {row.name} ({row.from_entity_type} -> {row.to_entity_type}, "
        f"{row.cardinality}{alias_part})"
    )


def build_refinement_prompt(
    *,
    entity_types: list[EntityTypeDefinition],
    relationship_types: list[RelationshipTypeDefinition],
) -> str:
    """Render the full refinement request as a single user message."""
    entity_block = "\n".join(_entity_type_line(row) for row in entity_types) or "(none)"
    relationship_block = (
        "\n".join(_relationship_line(row) for row in relationship_types) or "(none)"
    )
    return (
        f"{_PHILOSOPHY}\n"
        f"ENTITY TYPES IN THIS PROJECT:\n{entity_block}\n\n"
        f"RELATIONSHIP TYPES IN THIS PROJECT:\n{relationship_block}\n\n"
        f"{_OUTPUT_CONTRACT}"
    )


def example_proposal_json() -> str:
    """A worked example used only in docs / tests (never sent to the model)."""
    return json.dumps(
        {
            "entity_types": [
                {
                    "name": "asset",
                    "disposition": "world",
                    "parent_type": None,
                    "rationale": (
                        "An asset is a rigid shared entity; it cannot stop "
                        "being that asset while keeping identity, so it belongs "
                        "in the world DAG."
                    ),
                },
                {
                    "name": "review_task",
                    "disposition": "operational",
                    "rationale": (
                        "A review task is a private workflow record; two "
                        "operators would not necessarily share the same task."
                    ),
                },
                {
                    "name": "assigned_reviewer",
                    "disposition": "demote_to_attribute",
                    "attribute_on": "user_account",
                    "attribute_name": "assignment_role",
                    "implies_relationship": True,
                    "rationale": (
                        "Being assigned as a reviewer is an anti-rigid role an "
                        "account can gain and lose, so it should not be a "
                        "world subtype."
                    ),
                },
            ],
            "relationship_consolidations": [
                {
                    "deprecate": "staff_member_of",
                    "into": "employed_by",
                    "as_alias": True,
                    "rationale": "staff_member_of is a synonym of employed_by.",
                }
            ],
        },
        indent=2,
    )


__all__ = ["build_refinement_prompt", "example_proposal_json"]
