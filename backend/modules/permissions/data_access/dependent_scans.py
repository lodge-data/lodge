"""Queue the reclassification of what a data change reaches.

A write that a related classification rule reads leaves a dependent scan naming
the records it changed (migration 0823). Taking a scan queues the
reclassification of every record within the rule's reach of those seeds. Each
of them keeps its committed requirement until its reclassification commits
(migration 0888), so nothing is hidden while the scan waits or runs. Whatever
cannot be reached record by record (a neighborhood too large, a path mixing
relationship and lineage steps, a rule that also selects relationships)
reapplies the whole rule instead.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import NamedTuple

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.dependents import (
    NEIGHBORHOOD_LIMIT,
    NeighborhoodTooLarge,
    enqueue_dependent_records,
    lineage_neighborhood,
    reach_of,
    rule_dependents,
)
from backend.modules.permissions.data_access.governance_records import entity_seeds
from backend.modules.permissions.data_access.rule_store import RuleNotFound, StoredRule, get_rule
from backend.modules.permissions.data_access.rules import ClassificationRule

logger = logging.getLogger(__name__)
SessionFactory = Callable[[], Session]
SCANS_PER_RULE = 1000

Record = tuple[str, uuid.UUID]


class _Unreachable(Exception):
    """The reach of this scan cannot be found record by record."""


class _Claim(NamedTuple):
    project_id: uuid.UUID
    rule_id: uuid.UUID
    scans: dict[int, list[Record]]


def drain_dependent_scans(open_session: SessionFactory, *, max_rules: int = 200) -> int:
    """Take open scans, one rule per transaction; returns the scans closed.

    A scan that fails for any other reason also falls back to reapplying its
    rule, so an error can never leave the reached records unclassified.
    """
    closed = 0
    for _ in range(max_rules):
        claim: _Claim | None = None
        try:
            with open_session() as session:
                claim = _claim(session)
                if claim is None:
                    return closed
                try:
                    _take(session, claim)
                    _close(session, claim)
                except _Unreachable as exc:
                    logger.info("Reapplying access rule %s: %s", claim.rule_id, exc)
                    _reapply_and_close(session, claim)
                session.commit()
        except Exception:
            if claim is None:
                raise
            logger.exception("Dependent scan of rule %s failed; reapplying it", claim.rule_id)
            with open_session() as session:
                _reapply_and_close(session, claim)
                session.commit()
        closed += len(claim.scans)
    return closed


def _claim(session: Session) -> _Claim | None:
    first = session.execute(
        text(
            "SELECT project_id, rule_id FROM lodge_private.access_dependent_scans "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
        )
    ).one_or_none()
    if first is None:
        return None
    rows = session.execute(
        text(
            "SELECT id, seeds FROM lodge_private.access_dependent_scans WHERE rule_id = :rule "
            "ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED"
        ),
        {"rule": first.rule_id, "limit": SCANS_PER_RULE},
    ).all()
    return _Claim(first.project_id, first.rule_id, {row.id: _records(row.seeds) for row in rows})


def _records(seeds: list[dict[str, str]]) -> list[Record]:
    return [(seed["kind"], uuid.UUID(seed["id"])) for seed in seeds if seed.get("id")]


def _take(session: Session, claim: _Claim) -> None:
    stored = _enabled_classification(session, claim.project_id, claim.rule_id)
    if stored is None:
        return
    seeds = {record for records in claim.scans.values() for record in records}
    if not seeds:
        raise _Unreachable("the change named no records")
    enqueue_dependent_records(
        session, claim.project_id, _reach(session, claim.project_id, stored, seeds)
    )


def _enabled_classification(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> StoredRule | None:
    try:
        stored = get_rule(session, project_id, rule_id)
    except RuleNotFound:
        return None
    if not stored.enabled or not isinstance(stored.rule, ClassificationRule):
        return None
    return stored


def _reach(
    session: Session, project_id: uuid.UUID, stored: StoredRule, seeds: set[Record]
) -> set[Record]:
    """Every record whose requirement under `stored` can read one of `seeds`."""
    reach = reach_of([stored])
    rule = stored.rule
    assert isinstance(rule, ClassificationRule)
    if rule.target != "record":
        raise _Unreachable("it classifies table rows, which are not held record by record")
    if reach.entity_hops and reach.lineage_hops:
        raise _Unreachable("its paths mix relationship and lineage steps")
    if reach.entity_hops and rule.selector.asset_kinds - {AssetKind.ENTITY}:
        raise _Unreachable("it selects records that relationship paths do not reach")
    reached = set(seeds)
    try:
        if reach.entity_hops:
            entities = {identifier for kind, identifier in seeds if kind == "entity"}
            relationships = [identifier for kind, identifier in seeds if kind == "relationship"]
            if relationships:
                entities |= entity_seeds(session, project_id, AssetKind.RELATIONSHIP, relationships)
            dependents = rule_dependents(session, project_id, entities, [stored], reach.entity_hops)
            reached |= {("entity", identifier) for identifier in dependents}
        if reach.lineage_hops:
            reached |= lineage_neighborhood(session, project_id, seeds, reach.lineage_hops)
    except NeighborhoodTooLarge as exc:
        raise _Unreachable(str(exc)) from exc
    if len(reached) > NEIGHBORHOOD_LIMIT:
        raise _Unreachable(f"more than {NEIGHBORHOOD_LIMIT} records are affected")
    return reached


def _reapply_and_close(session: Session, claim: _Claim) -> None:
    """Fall back to applying the whole rule again."""
    session.execute(
        text("SELECT lodge_private.reapply_classification_rules(ARRAY[CAST(:rule AS uuid)])"),
        {"rule": claim.rule_id},
    )
    _close(session, claim)


def _close(session: Session, claim: _Claim) -> None:
    session.execute(
        text("DELETE FROM lodge_private.access_dependent_scans WHERE id = ANY(:ids)"),
        {"ids": list(claim.scans)},
    )


__all__ = ["drain_dependent_scans"]
