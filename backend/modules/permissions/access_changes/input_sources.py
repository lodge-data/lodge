"""What a data-reading rule reads, and whether a person has approved it yet.

A linked-record grant ("managers see the athletes they manage") follows a
relationship from each person's linked record. It counts only content a person
approved: the records as they are today, and the current revision of each
mapping that produces the relationship it follows. Without an approval the
rule gives nobody keys, which is easy to miss, so the setup read, the approval
card and the who-sees-what check all say so in plain English.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.permissions.data_access.input_approvals import (
    current_approvals,
    input_review_required,
)
from backend.modules.permissions.data_access.rule_store import StoredRule
from backend.modules.permissions.data_access.rules import GrantRule, RelatedValues

NO_APPROVED_INPUT = "no approved input yet"


@dataclass(frozen=True)
class MappingSource:
    """An active mapping that writes a relationship a grant follows."""

    mapping_id: uuid.UUID
    name: str
    relationship_types: tuple[str, ...]
    # The newest certified revision of its table, or None when it has none yet.
    materialization_id: uuid.UUID | None

    def as_json(self) -> dict[str, Any]:
        return {
            "mapping_id": str(self.mapping_id),
            "name": self.name,
            "relationship_types": list(self.relationship_types),
            "materialization_id": (
                str(self.materialization_id) if self.materialization_id else None
            ),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MappingSource:
        materialization = data.get("materialization_id")
        return cls(
            uuid.UUID(data["mapping_id"]),
            data["name"],
            tuple(data.get("relationship_types", [])),
            uuid.UUID(materialization) if materialization else None,
        )


def followed_relationships(rule: GrantRule) -> set[str]:
    """The record relationship types a linked-record grant follows."""
    followed: set[str] = set()
    for scope in rule.scopes:
        if isinstance(scope.values, RelatedValues):
            followed.update(
                step.relationship_type for step in scope.values.path if step.domain == "entity"
            )
    return followed


def relationship_sources(session: Session, project_id: uuid.UUID) -> list[MappingSource]:
    """Every active Main mapping that writes relationships, with what it writes."""
    rows = session.execute(
        text(
            "SELECT m.id, m.name, produced.types, latest.id AS materialization_id "
            "FROM tabular_ontology_mappings m "
            "CROSS JOIN LATERAL (SELECT array_agg(DISTINCT r->>'relationship_type' "
            "ORDER BY r->>'relationship_type') AS types FROM jsonb_array_elements("
            "CASE WHEN jsonb_typeof(m.mapping_config->'relationship_mappings') = 'array' "
            "THEN m.mapping_config->'relationship_mappings' ELSE '[]'::jsonb END) r "
            "WHERE r->>'relationship_type' IS NOT NULL) produced "
            "LEFT JOIN LATERAL (SELECT a.id FROM asset_materializations a "
            "WHERE a.project_id = m.project_id AND a.asset_kind = 'datatable' "
            "AND a.asset_id = m.datatable_id AND "
            f"{main_owned_sql('a', table='asset_materializations')} "
            "AND a.metadata_json->>'transaction_id' IS NOT NULL "
            "ORDER BY a.emitted_at DESC, a.id DESC LIMIT 1) latest ON true "
            "WHERE m.project_id = :project AND m.status = 'active' "
            f"AND {main_owned_sql('m', table='tabular_ontology_mappings')} "
            "AND produced.types IS NOT NULL ORDER BY m.name, m.id"
        ),
        {"project": project_id},
    ).all()
    return [
        MappingSource(mapping_id, name, tuple(types), materialization_id)
        for mapping_id, name, types, materialization_id in rows
    ]


def sources_for(rule: GrantRule, catalog: list[MappingSource]) -> list[MappingSource]:
    """The mappings in ``catalog`` that write a relationship the grant follows."""
    followed = followed_relationships(rule)
    return [
        replace(source, relationship_types=tuple(sorted(followed & set(source.relationship_types))))
        for source in catalog
        if followed & set(source.relationship_types)
    ]


def producing_sources(
    session: Session, project_id: uuid.UUID, rule: GrantRule
) -> list[MappingSource]:
    """Active Main mappings whose relationship mappings write what the rule follows."""
    if not followed_relationships(rule):
        return []
    return sources_for(rule, relationship_sources(session, project_id))


def input_state(session: Session, stored: StoredRule) -> dict[str, Any]:
    """Whether the rule's inputs are approved: approved, in_review, missing or not_needed."""
    if not input_review_required(stored.rule):
        return {"required": False, "state": "not_needed", "approval_ids": [], "sources": []}
    approvals = current_approvals(session, stored) if stored.enabled else []
    in_review = bool(
        session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM access_input_approvals WHERE rule_id = :rule "
                "AND rule_version = :version AND completed_at IS NULL AND revoked_at IS NULL)"
            ),
            {"rule": stored.id, "version": stored.version},
        )
    )
    sources = (
        producing_sources(session, stored.project_id, stored.rule)
        if isinstance(stored.rule, GrantRule)
        else []
    )
    return {
        "required": True,
        "state": "approved" if approvals else "in_review" if in_review else "missing",
        "approval_ids": [str(approval) for approval in approvals],
        "sources": [source.as_json() for source in sources],
    }


def idle_grant_warnings(
    session: Session,
    project_id: uuid.UUID,
    rules: list[StoredRule],
    grants: dict[str, list[Any]],
) -> list[dict[str, Any]]:
    """Every enabled data-driven grant that gives nobody a key right now, with why.

    ``grants`` is each person's live grant rows, as ``simulate.live_grants``
    reads them: (key, dimension, source kind, source rule id).
    """
    sources_in_use = {row[3] for rows in grants.values() for row in rows if row[3]}
    linked_people = int(
        session.scalar(
            text(
                "SELECT count(DISTINCT (principal_kind, principal_id)) "
                "FROM access_principal_links WHERE project_id = :project"
            ),
            {"project": project_id},
        )
        or 0
    )
    found = []
    for stored in rules:
        rule = stored.rule
        if not stored.enabled or not isinstance(rule, GrantRule):
            continue
        if rule.selector.source not in {"linked_entity", "claim"}:
            continue
        if stored.id in sources_in_use or stored.applied_version != stored.version:
            continue
        state = input_state(session, stored)["state"]
        if state == "missing":
            reason = NO_APPROVED_INPUT
        elif state == "in_review":
            reason = "the review of what it reads is still running"
        elif rule.selector.source == "claim":
            reason = "no one holds a matching verified claim"
        elif linked_people == 0:
            reason = "no one is linked to a record yet"
        else:
            reason = "none of the linked people's records lead to a key"
        found.append(
            {
                "code": "grant_gives_no_keys",
                "rule": str(stored.id),
                "name": stored.name,
                "input_state": state,
                "reason": reason,
                "message": f"The rule “{stored.name}” gives nobody access: {reason}.",
            }
        )
    return found


def _named(sources: list[MappingSource]) -> str:
    return ", ".join(f"“{source.name}”" for source in sources)


def approval_sentence(rule_name: str, sources: list[MappingSource], *, approved: bool) -> str:
    """What approving a change also approves for one data-reading rule.

    `approved` gives the sentence for a change already approved, which reports
    what approval covered instead of advising whether to give it.
    """
    certified = [source for source in sources if source.materialization_id is not None]
    uncertified = [source for source in sources if source.materialization_id is None]
    if approved:
        sentence = f"Approving also approved the records “{rule_name}” read at the time"
    else:
        sentence = f"Approving also approves the records “{rule_name}” reads today"
    if certified:
        one = len(certified) == 1
        noun = "mapping" if one else "mappings"
        sentence += (
            f", and the {noun} {_named(certified)} that links them. "
            f"That covers every later sync of the {noun} until someone changes "
            f"{'it' if one else 'them'}"
        )
        if not approved:
            sentence += (
                ", so approve only if you trust everyone who edits "
                f"{'its table' if one else 'their tables'}"
            )
    sentence += "."
    if uncertified:
        if len(uncertified) == 1:
            subject, verb, adds = "mapping", "had" if approved else "has", "Rows it adds"
        else:
            subject, verb, adds = "mappings", "had" if approved else "have", "Rows they add"
        sentence += (
            f" The {subject} {_named(uncertified)} {verb} no reviewed revision yet. "
            f"{adds} later wait for a separate review."
        )
    return sentence
