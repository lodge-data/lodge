"""Property value-alias merging and merge-proposal discovery.

One implementation serves the admin REST route AND the Ontology Studio
agent tool: the alias-learning rules (chain flattening, reversal
protection, enum extension) are subtle enough that two copies would
drift. The operator (human or agent acting on operator instruction)
decides; one decision upgrades the corpus; nothing auto-merges.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.ops.audit_log import record_event
from backend.models.knowledge.ontology_property_definitions import (
    OntologyPropertyDefinition,
)
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)

MERGEABLE_VALUE_TYPES = ("string", "enum", "url")
_PROPOSAL_DISTINCT_VALUE_BOUND = 50_000


def merge_proposal_preview(project_id: uuid.UUID) -> dict[str, Any]:
    """Disclose the suggestion scan's bound and where complete source records live."""

    return {
        "distinct_value_limit": _PROPOSAL_DISTINCT_VALUE_BOUND,
        "source_records_url": f"/api/ontology/entities/page?project_id={project_id}",
    }


class PropertyNotFoundError(ValueError):
    """The canonical property definition does not exist (or is deprecated)."""


class PropertyValueMergeError(ValueError):
    """The merge request is invalid (bad values or unmergeable type)."""


@dataclass(frozen=True)
class PropertyValueMergeResult:
    aliases_learned: int
    entities_resynced: int
    relationships_resynced: int


def merge_property_value_spellings(
    session: Session,
    *,
    project: Project,
    property_name: str,
    canonical_value: str,
    values: list[str],
    actor: Any,
) -> PropertyValueMergeResult:
    """Merge observed value spellings into one canonical value.

    Teaches ``value_aliases`` on the canonical definition (future extractions
    normalize at write time) and retroactively re-syncs every typed row whose
    ``value_text`` matches a merged spelling — the display model keeps the
    verbatim document value; only the filter/facet surface becomes canonical.
    The caller commits.
    """
    from backend.modules.ontology.property_values.merge_proposal_cache import (
        forget_merge_proposals,
    )

    forget_merge_proposals(project.id)
    from backend.modules.ontology.property_values.service import (
        sync_property_values_for_entity_ids,
        sync_property_values_for_relationship_ids,
    )

    canonical = canonical_value.strip()
    if not canonical:
        raise PropertyValueMergeError("canonical_value is required")
    merged = [value.strip() for value in values if value.strip()]
    # Exclude only the EXACT canonical spelling: case variants ('wi' vs 'WI')
    # still need an alias entry, or their rows never normalize.
    merged = [value for value in merged if value != canonical]
    if not merged:
        raise PropertyValueMergeError(
            "values must contain at least one spelling other than the canonical value"
        )

    definition = session.scalars(
        sa.select(OntologyPropertyDefinition)
        .where(col(OntologyPropertyDefinition.project_id) == project.id)
        .where(col(OntologyPropertyDefinition.name) == property_name)
        .where(col(OntologyPropertyDefinition.deprecated_at).is_(None))
        # Concurrent merges on one definition read-modify-write the whole
        # alias map; the row lock makes the second writer see the first.
        .with_for_update()
    ).first()
    if definition is None:
        raise PropertyNotFoundError(f"canonical property {property_name!r} does not exist")
    if definition.value_type not in MERGEABLE_VALUE_TYPES:
        raise PropertyValueMergeError(
            f"{definition.value_type} properties parse from raw text; "
            "value merging applies to string, enum, and url properties"
        )

    existing = {str(k).strip().lower(): str(v) for k, v in (definition.value_aliases or {}).items()}
    learned = 0
    for value in merged:
        key = value.lower()
        if existing.get(key) == canonical:
            continue
        existing[key] = canonical
        learned += 1
    # Flatten the map so lookup stays single-hop (parse never chains):
    # entries whose TARGET is a merged spelling re-point to the new
    # canonical (chain: wisc.->Wisconsin then Wisconsin->WI), and an entry
    # keyed by the new canonical is dropped (reversal: Wisconsin->WI then
    # WI->Wisconsin would otherwise leave a 2-cycle). Last-write-wins:
    # the operator's newest decision is the authority.
    merged_lower = {value.lower() for value in merged}
    for key, target in list(existing.items()):
        if target.lower() in merged_lower and target != canonical:
            existing[key] = canonical
            learned += 1
    # Drop an entry keyed by the canonical ONLY when it points elsewhere
    # (a would-be 2-cycle from a reversal). When it points at the
    # canonical itself it IS the merge: for case variants ('DE PERE' ->
    # 'De Pere') the alias key equals the canonical's lowercase, and
    # popping it would silently undo the merge just learned.
    if existing.get(canonical.lower(), canonical) != canonical:
        existing.pop(canonical.lower(), None)
    definition.value_aliases = existing
    if definition.value_type == "enum":
        enum_values = [str(v) for v in (definition.enum_values or [])]
        if canonical not in enum_values:
            definition.enum_values = [*enum_values, canonical]
    session.add(definition)
    session.flush()

    # Targeted re-sync: only targets whose typed row carries a merged
    # spelling (or the canonical, whose rows are already correct but cheap
    # to include and self-heal casing).
    # Chains re-point old targets, so rows sitting on a re-pointed target
    # ('Wisconsin' rows after wisc.->Wisconsin, Wisconsin->WI) need the
    # re-sync too: target every spelling that now aliases to the canonical.
    lowered = sorted(
        {value.lower() for value in merged}
        | {key for key, target in existing.items() if target == canonical}
    )
    match = sa.and_(
        col(OntologyPropertyValue.project_id) == project.id,
        col(OntologyPropertyValue.property_name) == definition.name,
        sa.func.lower(col(OntologyPropertyValue.value_text)).in_(lowered),
    )
    entity_ids = [
        row[0]
        for row in session.execute(
            sa.select(sa.distinct(col(OntologyPropertyValue.entity_id))).where(
                match, col(OntologyPropertyValue.entity_id).is_not(None)
            )
        )
    ]
    relationship_ids = [
        row[0]
        for row in session.execute(
            sa.select(sa.distinct(col(OntologyPropertyValue.relationship_id))).where(
                match, col(OntologyPropertyValue.relationship_id).is_not(None)
            )
        )
    ]
    sync_property_values_for_entity_ids(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=entity_ids,
    )
    sync_property_values_for_relationship_ids(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        relationship_ids=relationship_ids,
    )
    from backend.modules.asset_graph.assets.network_graph_projection import (
        enqueue_network_projection_recompute,
    )

    enqueue_network_projection_recompute(session, project=project, source="property_value_merge")
    record_event(
        session=session,
        event_type="admin.ontology_property_values.merge",
        actor=actor,
        target_type="ontology_property_definition",
        target_id=str(definition.id),
        details={
            "project_id": str(project.id),
            "property_name": definition.name,
            "canonical_value": canonical,
            "merged_values": merged,
            "entities_resynced": len(entity_ids),
            "relationships_resynced": len(relationship_ids),
        },
    )
    return PropertyValueMergeResult(
        aliases_learned=learned,
        entities_resynced=len(entity_ids),
        relationships_resynced=len(relationship_ids),
    )


def _casefold(value: str) -> str:
    return value.casefold().strip()


def _scrub(value: str) -> str:
    collapsed = re.sub(r"\s+", " ", value.casefold().strip())
    return re.sub(r"[^\w ]+", "", collapsed)


class MergeProposalsDeadline(Exception):
    """The scan did not finish before the caller's deadline."""


def compute_merge_proposals(
    session: Session,
    project: Project,
    *,
    property_name: str | None = None,
    deadline: float | None = None,
) -> list[dict[str, Any]]:
    """Likely-duplicate value spellings, as a QUERY — never a table.

    Deterministic normalization only (casefold; then whitespace collapse +
    punctuation strip): 'WI'/'wi' or 'St Paul'/'St. Paul' group together,
    nothing fuzzier. The operator always decides; suggested canonical is the
    most-observed spelling. Spellings already covered by value_aliases have
    been re-synced away, so they never reappear here.

    Values are grouped one property at a time, in property-name order, until
    ``_PROPOSAL_DISTINCT_VALUE_BOUND`` distinct values are collected. Each
    statement reads only its own property's rows; a single statement over
    the project with ``property_name IN (...)`` walked every value row of
    every type in name order and discarded the non-string ones after reading
    them, minutes per call on a large project.

    ``deadline`` (``time.monotonic()``) bounds the scan: each statement runs
    under the time remaining, and ``MergeProposalsDeadline`` is raised when it
    runs out.
    """
    mergeable = {
        row[0]
        for row in session.execute(
            sa.select(col(OntologyPropertyDefinition.name)).where(
                col(OntologyPropertyDefinition.project_id) == project.id,
                col(OntologyPropertyDefinition.value_type).in_(list(MERGEABLE_VALUE_TYPES)),
            )
        )
    }
    if property_name is not None:
        mergeable &= {property_name}
    counts = _bounded_value_counts(session, project.id, sorted(mergeable), deadline=deadline)
    if len(counts) == _PROPOSAL_DISTINCT_VALUE_BOUND:
        # Every consumer labels this as a bounded preview. Complete source
        # values remain in the typed index and the record-reading APIs.
        logger.warning(
            "merge-proposals scanned the %sk distinct-value bound for "
            "project %s; tail values excluded from grouping",
            _PROPOSAL_DISTINCT_VALUE_BOUND // 1000,
            project.id,
        )

    proposals: list[dict[str, Any]] = []
    by_property: dict[str, list[tuple[str, int]]] = {}
    for name, value_text, count in counts:
        by_property.setdefault(name, []).append((value_text, count))
    for name, value_counts in sorted(by_property.items()):
        groups: dict[str, list[tuple[str, int]]] = {}
        for value, count in value_counts:
            key = _scrub(value)
            if not key:
                # Pure-punctuation values all scrub to "" and would form
                # one bogus group.
                continue
            groups.setdefault(key, []).append((value, count))
        for members in groups.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda item: (-item[1], item[0]))
            reason = (
                "case_variants"
                if len({_casefold(value) for value, _ in members}) == 1
                else "punctuation_variants"
            )
            proposals.append(
                {
                    "property_name": name,
                    "values": [{"value": value, "count": count} for value, count in members],
                    "suggested_canonical": members[0][0],
                    "reason": reason,
                }
            )
    return proposals


def _bounded_value_counts(
    session: Session,
    project_id: uuid.UUID,
    property_names: list[str],
    *,
    deadline: float | None,
) -> list[tuple[str, str, int]]:
    """``(property, value, count)`` in name then value order, up to the bound."""

    if deadline is None:
        return _value_counts(session, project_id, property_names, deadline=None)
    from sqlalchemy.exc import OperationalError

    from backend.modules.project_branches.main_references import (
        bounded_statement,
        is_statement_timeout,
    )

    try:
        # One savepoint for the scan; each statement runs under the time left.
        with bounded_statement(session, _remaining_ms(deadline)):
            return _value_counts(session, project_id, property_names, deadline=deadline)
    except OperationalError as exc:
        if is_statement_timeout(exc):
            raise MergeProposalsDeadline() from exc
        raise


def _value_counts(
    session: Session,
    project_id: uuid.UUID,
    property_names: list[str],
    *,
    deadline: float | None,
) -> list[tuple[str, str, int]]:
    counts: list[tuple[str, str, int]] = []
    for name in property_names:
        remaining = _PROPOSAL_DISTINCT_VALUE_BOUND - len(counts)
        if remaining <= 0:
            break
        if deadline is not None:
            session.execute(sa.text(f"SET LOCAL statement_timeout = {_remaining_ms(deadline)}"))
        rows = session.execute(
            sa.select(col(OntologyPropertyValue.value_text), sa.func.count())
            .where(
                col(OntologyPropertyValue.project_id) == project_id,
                col(OntologyPropertyValue.property_name) == name,
                col(OntologyPropertyValue.value_text).is_not(None),
            )
            .group_by(col(OntologyPropertyValue.value_text))
            .order_by(col(OntologyPropertyValue.value_text))
            .limit(remaining)
        ).all()
        counts.extend((name, str(value_text), int(count)) for value_text, count in rows)
    return counts


def _remaining_ms(deadline: float) -> int:
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise MergeProposalsDeadline()
    return remaining


__all__ = [
    "MERGEABLE_VALUE_TYPES",
    "MergeProposalsDeadline",
    "PropertyNotFoundError",
    "PropertyValueMergeError",
    "PropertyValueMergeResult",
    "compute_merge_proposals",
    "merge_property_value_spellings",
]
