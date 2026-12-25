"""Link entities by name: the ``text_mention`` inference mode.

A relationship type declares it on its ``inference_policy``::

    {"mode": "text_mention", "text_property": "headline"}

and every entity of the type's ``from_entity_type`` whose ``headline`` contains
the name (or an alias) of an entity of the ``to_entity_type`` gets one edge
of that type. Deterministic, so it runs on a schedule with no model, and
governed like every other projection: each pass is one projection run, every
edge carries its projector, its write scope and the name that matched, and
an edge that already exists is left alone.

The match is a whole word, case-insensitive, longest name first, so "Strait
of Hormuz" wins over "Hormuz" and "Iran" does not fire inside "Iranian"...
except that it does: word boundaries are the honest limit of a name matcher,
and "Iranian" is a mention of Iran. Names shorter than the policy's
``minimum_name_length`` are never searched for.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.inference_policy import (
    INFERENCE_MODE_TEXT_MENTION,
    normalize_relationship_inference_policy,
)

#: Source entities linked per pass. A pass is one projection run and one
#: transaction; the schedule comes back for the rest.
DEFAULT_PASS_LIMIT = 5_000

#: Confidence on every text-mention edge. Not 1.0: a name in a headline is
#: strong evidence of a mention and weak evidence of anything more, and the
#: brief and the graph both read confidence.
TEXT_MENTION_CONFIDENCE = 0.9


def text_mention_projector_id(relationship_type: str) -> str:
    return f"text_mention:{relationship_type}"


@dataclass(frozen=True)
class NameMatcher:
    """One compiled alternation over every searchable name, and the entity
    each name resolves to."""

    pattern: Optional[re.Pattern[str]]
    entity_by_name: Mapping[str, uuid.UUID]

    def find(self, text: Optional[str]) -> list[tuple[uuid.UUID, str]]:
        """Every distinct entity named in ``text``, with the name that hit,
        in order of first appearance."""

        if not text or self.pattern is None:
            return []
        seen: dict[uuid.UUID, str] = {}
        for match in self.pattern.finditer(text):
            entity_id = self.entity_by_name.get(match.group(0).casefold())
            if entity_id is not None and entity_id not in seen:
                seen[entity_id] = match.group(0)
        return list(seen.items())


def build_name_matcher(
    names: Iterable[tuple[uuid.UUID, str]], *, minimum_name_length: int
) -> NameMatcher:
    """Compile the searchable names. Longest first so an alternation tries
    "Strait of Hormuz" before "Hormuz"; a name two entities share resolves
    to neither, because a match that could mean either is not a mention of
    one of them."""

    owners: dict[str, set[uuid.UUID]] = {}
    display: dict[str, str] = {}
    for entity_id, raw in names:
        name = " ".join((raw or "").split())
        if len(name) < minimum_name_length:
            continue
        key = name.casefold()
        owners.setdefault(key, set()).add(entity_id)
        display.setdefault(key, name)
    entity_by_name = {key: next(iter(ids)) for key, ids in owners.items() if len(ids) == 1}
    if not entity_by_name:
        return NameMatcher(pattern=None, entity_by_name={})
    ordered = sorted(entity_by_name, key=lambda key: (-len(key), key))
    alternation = "|".join(re.escape(display[key]) for key in ordered)
    pattern = re.compile(rf"(?<![\w])(?:{alternation})(?![\w])", re.IGNORECASE)
    return NameMatcher(pattern=pattern, entity_by_name=entity_by_name)


@dataclass
class TextMentionSummary:
    relationship_type: str
    sources_scanned: int = 0
    sources_with_mentions: int = 0
    edges_created: int = 0
    edges_existing: int = 0
    run_id: Optional[uuid.UUID] = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "relationship_type": self.relationship_type,
            "sources_scanned": self.sources_scanned,
            "sources_with_mentions": self.sources_with_mentions,
            "edges_created": self.edges_created,
            "edges_existing": self.edges_existing,
            "run_id": str(self.run_id) if self.run_id else None,
            **self.details,
        }


def text_mention_relationship_types(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> list[RelationshipTypeDefinition]:
    """Enabled relationship types whose policy is ``text_mention``."""

    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .where(branch_scope_clause(RelationshipTypeDefinition))
        .order_by(col(RelationshipTypeDefinition.name))
    )
    if tenant_id is None:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    return [
        row
        for row in session.scalars(stmt).all()
        if normalize_relationship_inference_policy(row.inference_policy).get("mode")
        == INFERENCE_MODE_TEXT_MENTION
    ]


def text_mention_projects(session: Session) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    """Every (project, tenant) with at least one enabled text_mention type,
    for the schedule to walk."""

    stmt = (
        select(RelationshipTypeDefinition.project_id, RelationshipTypeDefinition.tenant_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .where(
            RelationshipTypeDefinition.inference_policy["mode"].astext
            == INFERENCE_MODE_TEXT_MENTION
        )
        .distinct()
    )
    return [(row[0], row[1]) for row in session.execute(stmt).all()]


def _entity_scope(stmt, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None):
    stmt = (
        stmt.where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
    )
    if tenant_id is None:
        return stmt.where(col(Entity.tenant_id).is_(None))
    return stmt.where(col(Entity.tenant_id) == tenant_id)


def target_names(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, entity_type: str
) -> list[tuple[uuid.UUID, str]]:
    """Canonical names and aliases of every live entity of the target type."""

    stmt = _entity_scope(
        select(Entity.id, Entity.canonical_name, Entity.aliases).where(
            col(Entity.entity_type) == entity_type
        ),
        project_id=project_id,
        tenant_id=tenant_id,
    )
    names: list[tuple[uuid.UUID, str]] = []
    for entity_id, canonical_name, aliases in session.execute(stmt).all():
        names.append((entity_id, canonical_name))
        for alias in aliases or []:
            if isinstance(alias, str):
                names.append((entity_id, alias))
    return names


def link_text_mentions(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    relationship_type: RelationshipTypeDefinition,
    since: datetime | None,
    limit: int = DEFAULT_PASS_LIMIT,
    actor_id: uuid.UUID | None = None,
    trigger_kind: str = "schedule",
) -> TextMentionSummary:
    """One pass over the newest source entities: an edge per named target.

    ``since`` bounds the sources by the instant they claim for themselves
    (``valid_from``, the column the type's time binding fills), falling back
    to when a sync last touched them; ``None`` is a backfill over everything.
    The caller owns the commit.
    """

    policy = normalize_relationship_inference_policy(relationship_type.inference_policy)
    if policy.get("mode") != INFERENCE_MODE_TEXT_MENTION:
        raise ValueError(f"{relationship_type.name!r} is not a text_mention relationship type")
    text_property = str(policy["text_property"])
    summary = TextMentionSummary(relationship_type=relationship_type.name)

    matcher = build_name_matcher(
        target_names(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=relationship_type.to_entity_type,
        ),
        minimum_name_length=int(policy["minimum_name_length"]),
    )
    summary.details["target_names"] = len(matcher.entity_by_name)
    if matcher.pattern is None:
        return summary

    claimed_at = func.coalesce(Entity.valid_from, Entity.updated_at)
    stmt = _entity_scope(
        select(Entity).where(col(Entity.entity_type) == relationship_type.from_entity_type),
        project_id=project_id,
        tenant_id=tenant_id,
    )
    if since is not None:
        stmt = stmt.where(claimed_at >= since)
    stmt = stmt.order_by(claimed_at.desc(), col(Entity.id)).limit(max(1, limit))
    sources = list(session.scalars(stmt).all())
    summary.sources_scanned = len(sources)
    if not sources:
        return summary

    existing: set[tuple[uuid.UUID, uuid.UUID]] = {
        (source_id, target_id)
        for source_id, target_id in session.execute(
            select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.relationship_type) == relationship_type.name)
            .where(col(EntityRelationship.from_entity_id).in_([source.id for source in sources]))
        ).all()
    }

    run, envelope = start_projection_run(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        # The relationship type IS the source of these edges: its policy says
        # which text to read and which names to look for.
        source_asset_kind=AssetKind.RELATIONSHIP,
        source_asset_id=relationship_type.id,
        trigger_kind=trigger_kind,
        projector_id=text_mention_projector_id(relationship_type.name),
        write_scope=text_mention_projector_id(relationship_type.name),
        actor_id=actor_id,
        confidence=TEXT_MENTION_CONFIDENCE,
        metadata={
            "mode": INFERENCE_MODE_TEXT_MENTION,
            "text_property": text_property,
            "since": since.isoformat() if since else None,
            "limit": limit,
        },
    )
    summary.run_id = run.id
    for source in sources:
        text = (source.properties or {}).get(text_property)
        if not isinstance(text, str):
            text = None if text is None else str(text)
        hits = [
            (target_id, matched)
            for target_id, matched in matcher.find(text)
            if target_id != source.id
        ]
        if not hits:
            continue
        summary.sources_with_mentions += 1
        for target_id, matched in hits:
            if (source.id, target_id) in existing:
                summary.edges_existing += 1
                continue
            create_relationship(
                session,
                project_id,
                source.id,
                target_id,
                relationship_type.name,
                {"match": matched, "text_property": text_property},
                projection_envelope=envelope,
                valid_from=source.valid_from,
            )
            existing.add((source.id, target_id))
            summary.edges_created += 1
    complete_projection_run(session, run, metadata=summary.as_dict())
    return summary


def link_project_text_mentions(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    since: datetime | None,
    limit: int = DEFAULT_PASS_LIMIT,
    trigger_kind: str = "schedule",
) -> list[TextMentionSummary]:
    """Every enabled text_mention type of one project, one pass each."""

    return [
        link_text_mentions(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            relationship_type=relationship_type,
            since=since,
            limit=limit,
            trigger_kind=trigger_kind,
        )
        for relationship_type in text_mention_relationship_types(
            session, project_id=project_id, tenant_id=tenant_id
        )
    ]
