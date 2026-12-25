"""Find name-scanned card signals through the maintained project search index."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime
from typing import Mapping, Sequence

from sqlalchemy import bindparam, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.insights.freshness import claimed_at_sql

SIGNAL_CANDIDATES = 40


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_anchor(pattern: str) -> str:
    """Keep a selective literal window without changing Unicode case context."""
    if len(pattern) <= 32 or not pattern.isascii():
        return pattern
    word = max(
        re.finditer(r"[a-zA-Z0-9]{3,}", pattern),
        key=lambda match: match.end() - match.start(),
        default=None,
    )
    return word.group()[:32] if word else pattern


def _candidate_matches(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    exclude_id: uuid.UUID | None,
    timed_types: list[str],
    patterns: list[str],
    since: datetime,
    limit: int,
) -> list[tuple[uuid.UUID, int]]:
    """Newest timed names, using canonical terms without admitting alias matches.

    Materializing narrow search IDs avoids combining the global name index
    with a scan of every timed entity in the project. The maintained terms
    are only candidates: the entity's actual name and current scope decide
    admission before the existing signal limit.
    """
    if not timed_types or not patterns:
        return []
    matchers = [f"%{_escape_like(pattern)}%" for pattern in patterns]
    statement = text(
        f"""
        WITH matched AS MATERIALIZED (
            SELECT DISTINCT entity_id
            FROM entity_search_terms
            WHERE project_id = :project_id
              AND tenant_id IS NOT DISTINCT FROM :tenant_id
              AND archived_at IS NULL
              AND term_kind = 'canonical'
              AND lower(search_text) ILIKE ANY(:candidate_matchers)
        )
        SELECT e.id, (
            SELECT p.ordinal::integer - 1
            FROM unnest(CAST(:matchers AS text[])) WITH ORDINALITY AS p(matcher, ordinal)
            WHERE e.canonical_name ILIKE p.matcher
            ORDER BY p.ordinal
            LIMIT 1
        ) AS pattern_index
        FROM matched m JOIN entities e ON e.id = m.entity_id
        WHERE e.project_id = :project_id
          AND e.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND e.archived_at IS NULL
          AND (CAST(:exclude_id AS uuid) IS NULL OR e.id <> CAST(:exclude_id AS uuid))
          AND e.entity_type IN :timed_types
          AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
          AND {claimed_at_sql("e")} >= :since
          AND e.canonical_name ILIKE ANY(:matchers)
        ORDER BY {claimed_at_sql("e")} DESC, e.id
        LIMIT :limit
        """
    ).bindparams(bindparam("timed_types", expanding=True))
    matches = session.execute(
        statement,
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "exclude_id": exclude_id,
            "timed_types": timed_types,
            "since": since,
            "matchers": matchers,
            "candidate_matchers": [
                f"%{_escape_like(_search_anchor(pattern))}%" for pattern in patterns
            ],
            "limit": limit,
            **branch_scope_sql_params(),
        },
    ).all()
    return [(row[0], row[1]) for row in matches]


def _load_entities(session: Session, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Entity]:
    return (
        {row.id: row for row in session.exec(select(Entity).where(col(Entity.id).in_(ids)))}
        if ids
        else {}
    )


def _matched_rows(
    matches: Sequence[tuple[uuid.UUID, int]],
    patterns: Sequence[str],
    rows: Mapping[uuid.UUID, Entity],
) -> list[tuple[Entity, str]]:
    return [
        (rows[entity_id], patterns[pattern_index])
        for entity_id, pattern_index in matches
        if entity_id in rows
    ]


def signal_candidates(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    exclude_id: uuid.UUID,
    timed_types: list[str],
    patterns: list[str],
    since: datetime,
) -> list[tuple[Entity, str]]:
    matches = _candidate_matches(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        exclude_id=exclude_id,
        timed_types=timed_types,
        patterns=patterns,
        since=since,
        limit=SIGNAL_CANDIDATES,
    )
    return _matched_rows(
        matches, patterns, _load_entities(session, [entity_id for entity_id, _ in matches])
    )


def signal_candidates_batch(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    subjects: Mapping[uuid.UUID, Sequence[str]],
    timed_types: list[str],
    since: datetime,
) -> dict[uuid.UUID, list[tuple[Entity, str]]]:
    """Share identical searches in this source view, retaining each subject's exclusion.

    One additional candidate is sufficient for every subject's forty-row window:
    removing its own ID can discard at most one row. Unique searches keep the
    ordinary query and exclusion, so batching does no extra database work.
    """
    groups: dict[tuple[str, ...], list[uuid.UUID]] = defaultdict(list)
    for subject_id, patterns in subjects.items():
        groups[tuple(patterns)].append(subject_id)
    candidate_matches = {}
    all_ids: set[uuid.UUID] = set()
    for patterns, subject_ids in groups.items():
        shared = len(subject_ids) > 1
        matches = _candidate_matches(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            exclude_id=None if shared else subject_ids[0],
            timed_types=timed_types,
            patterns=list(patterns),
            since=since,
            limit=SIGNAL_CANDIDATES + int(shared),
        )
        candidate_matches[patterns] = matches
        all_ids.update(entity_id for entity_id, _ in matches)
    rows = _load_entities(session, list(all_ids))
    result: dict[uuid.UUID, list[tuple[Entity, str]]] = {}
    for patterns, subject_ids in groups.items():
        candidates = _matched_rows(candidate_matches[patterns], patterns, rows)
        for subject_id in subject_ids:
            result[subject_id] = [row for row in candidates if row[0].id != subject_id][
                :SIGNAL_CANDIDATES
            ]
    return result
