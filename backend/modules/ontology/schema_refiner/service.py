"""Schema refiner: propose a rigidity-driven restructuring, then apply it.

``propose`` reads a project's entity + relationship type definitions, sends
them plus the schema doctrine to the project's CONFIGURED chat LLM (the same
``get_active_agent`` registry path the tabular proposer and resolution
scoring use -- no provider is hardcoded), and parses a strict, categorical
proposal the operator reviews.

``apply`` writes an APPROVED proposal: it sets stratum / parent, deprecates
demoted roles, and consolidates relationships in a project-agnostic,
idempotent, provenance-stamped pass that any project can drive.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Optional

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.llm_proposers.safety import (
    _scrub_secrets,
    _truncate_reason,
    _validate_base_url,
)
from backend.modules.ontology.schema_refiner.parsing import parse_llm_proposal
from backend.modules.ontology.schema_refiner.prompt import build_refinement_prompt
from backend.modules.ontology.schema_refiner.proposal import (
    DISPOSITION_DEMOTE,
    DISPOSITION_WORLD,
    STRATUM_DISPOSITIONS,
    EntityTypeProposal,
    RefinementProposal,
)
from backend.modules.ontology.schema_refiner.validation import (
    entity_types_by_name,
    relationship_types_by_name,
    validate_proposal,
)

logger = logging.getLogger(__name__)

# Marker stamped on every row this pass touches so an operator can audit and
# revert. The prior stratum/parent is captured on the first change only, so
# re-applying the same proposal never overwrites the original state.
PROVENANCE = "schema-refiner-v1"

# Type given to a demoted role's attribute when it is materialized as a
# property on the target type. Roles carry a label, so a string column.
_DEMOTED_ATTRIBUTE_TYPE = "string"

# Output budget for the model. A full project's type list yields a larger
# proposal than a single tabular-mapping config, so give it more room.
_MAX_OUTPUT_TOKENS = 4096


@dataclass(frozen=True)
class EntityTypeOutcome:
    name: str
    action: str  # "reclassified" | "demoted" | "unchanged"
    disposition: str
    stratum: Optional[str] = None
    parent_type: Optional[str] = None
    attribute_on: Optional[str] = None
    attribute_name: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "action": self.action,
            "disposition": self.disposition,
            "stratum": self.stratum,
            "parent_type": self.parent_type,
            "attribute_on": self.attribute_on,
            "attribute_name": self.attribute_name,
        }


@dataclass(frozen=True)
class RelationshipOutcome:
    deprecate: str
    into: str
    as_alias: bool
    action: str  # "consolidated" | "unchanged"

    def as_dict(self) -> dict[str, Any]:
        return {
            "deprecate": self.deprecate,
            "into": self.into,
            "as_alias": self.as_alias,
            "action": self.action,
        }


@dataclass
class ApplyResult:
    entity_types: list[EntityTypeOutcome] = field(default_factory=list)
    relationships: list[RelationshipOutcome] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        changed = sum(1 for o in self.entity_types if o.action != "unchanged")
        changed += sum(1 for o in self.relationships if o.action != "unchanged")
        return {
            "changed": changed,
            "entity_types": [o.as_dict() for o in self.entity_types],
            "relationships": [o.as_dict() for o in self.relationships],
        }


# ---------------------------------------------------------------------------
# propose
# ---------------------------------------------------------------------------


async def propose(session: Session, project: Project) -> RefinementProposal:
    """Ask the configured LLM to refine ``project``'s schema.

    Never writes. Returns a :class:`RefinementProposal`; on any failure to
    produce one (no agent, rejected base URL, non-JSON, malformed, or an
    LLM proposal that isn't self-consistent) it returns a proposal whose
    ``fallback_reason`` explains the miss so the review UI can show it.
    """
    try:
        agent = _get_agent(session)
    except _NoAgentError as exc:
        return RefinementProposal(
            fallback_reason=f"No active LLM agent configured ({exc})."
        )

    try:
        _validate_base_url(agent.base_url)
    except ValueError as exc:
        return RefinementProposal(fallback_reason=f"Agent base_url rejected: {exc}.")

    entity_types = sorted(
        entity_types_by_name(session, project).values(), key=lambda r: r.name
    )
    if not entity_types:
        return RefinementProposal(
            fallback_reason="This project has no entity types to refine yet."
        )
    relationship_types = sorted(
        relationship_types_by_name(session, project).values(), key=lambda r: r.name
    )

    prompt = build_refinement_prompt(
        entity_types=entity_types, relationship_types=relationship_types
    )

    try:
        raw = await _complete(agent=agent, prompt=prompt)
    except Exception as exc:  # noqa: BLE001 - network / SDK errors surface as a reason
        logger.warning("Schema refiner LLM call failed", exc_info=True)
        first_line = str(exc).splitlines()[0] if str(exc) else ""
        return RefinementProposal(
            fallback_reason=_truncate_reason(
                _scrub_secrets(f"LLM call failed ({type(exc).__name__}): {first_line}")
            )
        )

    proposal, reason = parse_llm_proposal(raw)
    if proposal is None:
        return RefinementProposal(fallback_reason=reason)

    try:
        validate_proposal(session, project, proposal)
    except Exception as exc:  # InvalidProposalError; keep the operator informed
        logger.info("Schema refiner produced an inconsistent proposal: %s", exc)
        return RefinementProposal(
            fallback_reason=f"AI proposed an inconsistent schema: {exc}"
        )
    return proposal


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def apply(
    session: Session,
    project: Project,
    proposal: RefinementProposal,
    actor_id: Optional[Any] = None,
) -> ApplyResult:
    """Apply an APPROVED proposal in the caller's transaction.

    Re-validates the submitted proposal (an operator may have edited it),
    then writes only the diffs: sets stratum / parent for reclassified types,
    deprecates demoted roles and materializes their attribute on the target
    type, and consolidates relationships. Idempotent -- re-applying the same
    proposal is a no-op. Flushes but does not commit; the caller owns the
    transaction boundary (atomicity).
    """
    validate_proposal(session, project, proposal)

    existing = entity_types_by_name(session, project, include_deprecated=True)
    relationships = relationship_types_by_name(
        session, project, include_deprecated=True
    )
    actor = str(actor_id) if actor_id is not None else None
    result = ApplyResult()

    for item in proposal.entity_types:
        if item.disposition in STRATUM_DISPOSITIONS:
            result.entity_types.append(
                _apply_reclassify(existing[item.name], item, actor)
            )
        elif item.disposition == DISPOSITION_DEMOTE:
            result.entity_types.append(
                _apply_demotion(existing[item.name], existing, item, actor)
            )

    for consolidation in proposal.relationship_consolidations:
        result.relationships.append(
            _apply_consolidation(
                relationships[consolidation.deprecate],
                relationships[consolidation.into],
                as_alias=consolidation.as_alias,
            )
        )

    session.flush()
    return result


def _apply_reclassify(
    row: EntityTypeDefinition, item: EntityTypeProposal, actor: Optional[str]
) -> EntityTypeOutcome:
    desired_stratum = item.disposition
    desired_parent = item.parent_type if item.disposition == DISPOSITION_WORLD else None
    if row.stratum == desired_stratum and row.parent_type == desired_parent:
        return EntityTypeOutcome(
            name=item.name,
            action="unchanged",
            disposition=item.disposition,
            stratum=desired_stratum,
            parent_type=desired_parent,
        )
    _stamp_provenance(
        row,
        actor=actor,
        change="reclassify",
        extra={
            "prior_stratum": row.stratum,
            "prior_parent_type": row.parent_type,
        },
    )
    row.stratum = desired_stratum
    row.parent_type = desired_parent
    return EntityTypeOutcome(
        name=item.name,
        action="reclassified",
        disposition=item.disposition,
        stratum=desired_stratum,
        parent_type=desired_parent,
    )


def _apply_demotion(
    row: EntityTypeDefinition,
    existing: dict[str, EntityTypeDefinition],
    item: EntityTypeProposal,
    actor: Optional[str],
) -> EntityTypeOutcome:
    assert item.attribute_on is not None and item.attribute_name is not None
    target = existing[item.attribute_on]
    added_attribute = _ensure_attribute_property(target, item.attribute_name)
    newly_deprecated = row.deprecated_at is None
    already_recorded = (row.operational_config or {}).get(
        "schema_refiner", {}
    ).get("change") == "demote"

    if not newly_deprecated and not added_attribute and already_recorded:
        return EntityTypeOutcome(
            name=item.name,
            action="unchanged",
            disposition=item.disposition,
            attribute_on=item.attribute_on,
            attribute_name=item.attribute_name,
        )

    if newly_deprecated:
        row.deprecated_at = utcnow()
    _stamp_provenance(
        row,
        actor=actor,
        change="demote",
        extra={
            "demoted_to_attribute": {
                "on": item.attribute_on,
                "attribute": item.attribute_name,
                "implies_relationship": item.implies_relationship,
            }
        },
    )
    return EntityTypeOutcome(
        name=item.name,
        action="demoted",
        disposition=item.disposition,
        attribute_on=item.attribute_on,
        attribute_name=item.attribute_name,
    )


def _apply_consolidation(
    deprecated: RelationshipTypeDefinition,
    survivor: RelationshipTypeDefinition,
    *,
    as_alias: bool,
) -> RelationshipOutcome:
    changed = False
    if deprecated.deprecated_at is None:
        deprecated.deprecated_at = utcnow()
        changed = True
    if as_alias and deprecated.name not in (survivor.predicate_aliases or []):
        survivor.predicate_aliases = [
            *(survivor.predicate_aliases or []),
            deprecated.name,
        ]
        changed = True
    return RelationshipOutcome(
        deprecate=deprecated.name,
        into=survivor.name,
        as_alias=as_alias,
        action="consolidated" if changed else "unchanged",
    )


def _ensure_attribute_property(
    target: EntityTypeDefinition, attribute_name: str
) -> bool:
    """Add ``attribute_name`` as a string property on ``target`` if absent.

    Returns True when a property was added, False when it already existed.
    """
    props = list(target.properties or [])
    for prop in props:
        if isinstance(prop, dict) and prop.get("name") == attribute_name:
            return False
    props.append({"name": attribute_name, "type": _DEMOTED_ATTRIBUTE_TYPE})
    target.properties = props
    return True


def _stamp_provenance(
    row: EntityTypeDefinition,
    *,
    actor: Optional[str],
    change: str,
    extra: dict[str, Any],
) -> None:
    config = dict(row.operational_config or {})
    marker: dict[str, Any] = {
        "provenance": PROVENANCE,
        "change": change,
        "applied_by": actor,
        "applied_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    marker.update(extra)
    config["schema_refiner"] = marker
    row.operational_config = config


# ---------------------------------------------------------------------------
# Configured-LLM seams (monkeypatched in tests, exactly like llm_proposers)
# ---------------------------------------------------------------------------


class _NoAgentError(RuntimeError):
    pass


def _get_agent(session: Session) -> Any:
    """Resolve the project's configured chat agent from the registry."""
    from backend.core.llm.dispatch import get_active_agent

    try:
        return get_active_agent(session)
    except RuntimeError as exc:
        raise _NoAgentError(str(exc)) from exc


async def _complete(*, agent: Any, prompt: str) -> str:
    """Send the prompt to the configured agent and return raw text."""
    from backend.core.llm.client import make_async_chat_client

    client = make_async_chat_client(agent)
    response = await client.chat.completions.create(
        model=agent.model,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.0,
        max_tokens=_MAX_OUTPUT_TOKENS,
    )
    return response.choices[0].message.content or ""


__all__ = [
    "PROVENANCE",
    "ApplyResult",
    "EntityTypeOutcome",
    "RelationshipOutcome",
    "apply",
    "propose",
]
