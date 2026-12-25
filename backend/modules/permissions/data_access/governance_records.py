"""Worker steps that follow one change: reclassify records, refresh people."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.lock_contention import LockContended
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification import (
    classify_batch,
    clear_pending,
)
from backend.modules.permissions.data_access.classification_instances import remove_instances
from backend.modules.permissions.data_access.dependents import (
    NeighborhoodTooLarge,
    enqueue_dependent_records,
    enqueue_linked_principals,
    entity_neighborhood,
    has_linked_grants,
    lineage_neighborhood,
    reach_of,
    rule_dependents,
)
from backend.modules.permissions.data_access.grants import enabled_grant_rules, refresh_principal
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.principal_facts import candidate_principals
from backend.modules.permissions.data_access.record_source import (
    Record,
    record_id,
    records_by_id,
)
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule
from backend.modules.permissions.data_access.work import (
    WorkItem,
    enqueue_rule_change,
)

logger = logging.getLogger(__name__)
_CLAIM_ATTEMPTS = 11
_CLAIM_PAUSE_SECONDS = 0.1


def claim_requirements(session: Session, kind: AssetKind, records: Sequence[Record]) -> None:
    """Take the requirement lock (1964) of every record about to be reclassified.

    A person's save shares that lock for each record it writes or links to. This
    only ever tries for it and never queues, so PostgreSQL sees no deadlock to
    break and cannot cancel the save. A save still open after a second makes this
    recalculation give way: the caller rolls back and it runs again shortly.
    """
    keys = sorted(
        f"{kind.value}:{record.get('_access_logical_id', record['id'])}" for record in records
    )
    # What a record's change reaches further on is locked as it is reached.
    session.execute(text("SET LOCAL lock_timeout = '500ms'"))
    for attempt in range(_CLAIM_ATTEMPTS):
        if attempt:
            time.sleep(_CLAIM_PAUSE_SECONDS)
        if session.scalar(
            text(
                "SELECT coalesce(bool_and("
                "pg_try_advisory_xact_lock(hashtextextended(key, 1964))), true) "
                "FROM unnest(CAST(:keys AS text[])) key"
            ),
            {"keys": keys},
        ):
            return
    raise LockContended("a person is saving one of these records")


def process_records(
    session: Session, project_id: uuid.UUID, kind: AssetKind, items: Sequence[WorkItem]
) -> None:
    """Apply every enabled classification rule to the changed records of one kind."""
    ids = [uuid.UUID(item.target_id) for item in items if item.target_id]
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    records = records_by_id(
        session,
        project_id,
        kind,
        ids,
        for_update=True,
        include_archived=True,
        include_branches=True,
    )
    claim_requirements(session, kind, records)
    rules = [rule for rule in list_rules(session, project_id) if rule.enabled]
    classification = [
        rule
        for rule in rules
        if isinstance(rule.rule, ClassificationRule) and rule.rule.target == "record"
    ]
    resolver = KeyResolver(session, project_id)
    classify_batch(
        session, project_id, kind, records, classification, resolver, release_pending=True
    )
    found = {record_id(record) for record in records}
    gone = [identifier for identifier in ids if identifier not in found]
    if gone:
        remove_instances(session, project_id, kind, gone)
        clear_pending(session, project_id, kind, gone)
    expanding = [
        uuid.UUID(item.target_id)
        for item in items
        if item.target_id and item.payload.get("expand", True)
    ]
    if expanding:
        _expand(session, project_id, kind, expanding, rules)


def _expand(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    rules: Sequence[StoredRule],
) -> None:
    """Queue what these changes can change the access of, beyond the records themselves."""
    reach = reach_of(rules)
    linked = has_linked_grants(rules)
    if not reach.any and not linked:
        return
    seeds = entity_seeds(session, project_id, kind, ids)
    try:
        if reach.entity_hops and seeds:
            dependents = rule_dependents(session, project_id, seeds, rules, reach.entity_hops)
            enqueue_dependent_records(
                session,
                project_id,
                [("entity", identifier) for identifier in dependents - set(ids)],
            )
        if linked and seeds:
            hops = max(reach.entity_hops, 1)
            linked_entities = entity_neighborhood(session, project_id, seeds, hops)
            enqueue_linked_principals(session, project_id, linked_entities)
        if reach.lineage_hops:
            reached = lineage_neighborhood(
                session,
                project_id,
                [(kind.value, identifier) for identifier in ids],
                reach.lineage_hops,
            )
            enqueue_dependent_records(
                session, project_id, reached - {(kind.value, identifier) for identifier in ids}
            )
    except NeighborhoodTooLarge:
        logger.warning(
            "access change in project %s reaches too many records; reapplying rules", project_id
        )
        for stored in rules:
            related = reach_of([stored]).any or (
                isinstance(stored.rule, GrantRule)
                and stored.rule.selector.source == "linked_entity"
            )
            if related:
                enqueue_rule_change(session, project_id, stored.id, "rule_apply", None, stored.kind)


def entity_seeds(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    if kind == AssetKind.ENTITY:
        return set(ids)
    if kind == AssetKind.RELATIONSHIP:
        rows = session.execute(
            text(
                "SELECT from_entity_id, to_entity_id FROM entity_relationships "
                "WHERE project_id = :project AND id = ANY(:ids)"
            ),
            {"project": project_id, "ids": list(ids)},
        )
        from backend.modules.permissions.data_access.bundled_relationships import (
            bundled_endpoint_pairs,
        )

        bundled = bundled_endpoint_pairs(session, project_id, relationships=list(ids))
        return {end for pair in [*rows, *bundled] for end in pair}
    return set()


def principals_for(
    session: Session, project_id: uuid.UUID, rules: Sequence[StoredRule]
) -> list[tuple[str, str]]:
    """Everyone a grant rule can currently reach, including those a direct rule names."""
    named = {
        (rule.rule.selector.principal_kind, rule.rule.selector.principal_id)
        for rule in rules
        if isinstance(rule.rule, GrantRule) and rule.rule.selector.source == "direct"
    }
    found = set(candidate_principals(session, project_id))
    return sorted(found | {(kind, identifier) for kind, identifier in named if kind and identifier})


def process_principal(
    session: Session, item: WorkItem, rules: Sequence[StoredRule] | None = None
) -> None:
    """Refresh one principal's grants, or everyone's when the item names no one."""
    assert item.project_id is not None
    if rules is None:
        rules = enabled_grant_rules(session, item.project_id)
    resolver = KeyResolver(session, item.project_id)
    if item.principal_kind and item.target_id:
        for_everyone = False
        targets = [(item.principal_kind, item.target_id)]
    else:
        for_everyone = True
        targets = principals_for(session, item.project_id, rules)
    for kind, principal_id in targets:
        refresh_principal(session, item.project_id, kind, principal_id, rules, resolver)
    if for_everyone:
        _mark_sharing_rules_applied(session, item.project_id)


def _mark_sharing_rules_applied(session: Session, project_id: uuid.UUID) -> None:
    """Record that every item's sharing rules now reach everyone they name.

    Opening an item, or moving it so its open rule changes, queues this full
    refresh instead of a rule application of its own, and may cancel that
    item's pending sharing job. Every refresh above reloaded the rules under the
    project lock, and that lock is held until this transaction commits, so any
    sharing rule present now was given to everyone it reaches.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    session.execute(
        text(
            "UPDATE access_rules SET applied_version = version WHERE project_id = :project "
            "AND kind = 'grant' AND enabled AND applied_version <> version "
            "AND managed_for LIKE :sharing"
        ),
        {"project": project_id, "sharing": "sharing:%"},
    )


__all__ = [
    "claim_requirements",
    "principals_for",
    "process_principal",
    "process_records",
]
