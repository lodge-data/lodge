"""Approve complete cohort evidence and revalidate it before a benchmark publishes."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.authority import Action, Actor, Need, require
from backend.modules.permissions.data_access.dimension_names import key_in_project
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError, RuleNotFound


@dataclass(frozen=True)
class BenchmarkAuthorization:
    definition: AggregateReleaseDefinition
    actor: Actor
    source_snapshot: list[dict[str, Any]]
    authority_snapshot: list[dict[str, Any]]


def benchmark_selection_fingerprint(definition: AggregateReleaseDefinition) -> str:
    canonical = json.dumps(
        definition.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _require_owner(session: Session) -> None:
    owner = session.scalar(
        text(
            "SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid,c.relowner,'USAGE') "
            "FROM pg_roles r JOIN pg_class c ON "
            "c.oid='access_aggregate_rules'::regclass WHERE r.rolname=current_user"
        )
    )
    if not owner:
        raise PermissionError("Benchmark execution requires the trusted worker connection")


def _version(
    session: Session, project: uuid.UUID, rule: uuid.UUID, version: int, *, lock: bool
) -> Mapping[str, Any]:
    _require_owner(session)
    if lock:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": project},
        )
    row = (
        session.execute(
            text(
                "SELECT r.enabled,r.current_version,v.definition,v.approved_by,"
                "v.approved_at,v.revoked_at,"
                "v.source_snapshot,v.authority_snapshot FROM access_aggregate_rules r "
                "JOIN access_aggregate_rule_versions v "
                "ON v.rule_id=r.id AND v.version=:version WHERE r.id=:rule AND r.project_id=:p"
                + (" FOR UPDATE OF r,v" if lock else "")
            ),
            {"p": project, "rule": rule, "version": version},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise RuleNotFound("Benchmark version not found")
    if not row["enabled"] or row["current_version"] != version or row["revoked_at"] is not None:
        raise RuleConflict("This benchmark version is no longer eligible to publish")
    return dict(row)


def _audience_needs(
    session: Session, project: uuid.UUID, definition: AggregateReleaseDefinition
) -> set[Need]:
    from backend.modules.permissions.data_access.aggregate_store import (
        _audience_needs as audience_needs,
    )

    return audience_needs(session, project, definition)


def _tuples(session: Session, project: uuid.UUID, ids: set[uuid.UUID]) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT id,scope_requirements,markings FROM access_tuples WHERE "
            "project_id=:p AND id=ANY(:ids)"
        ),
        {"p": project, "ids": list(ids)},
    )
    found = {
        str(identifier): {
            "tuple_id": str(identifier),
            "scopes": scopes,
            "markings": [str(marking) for marking in markings],
        }
        for identifier, scopes, markings in rows
    }
    if len(found) != len(ids):
        raise RuleError("Cohort evidence contains an unavailable input restriction")
    return found


def _removal_needs(
    session: Session, project: uuid.UUID, requirements: Sequence[dict[str, Any]]
) -> set[Need]:
    needs: set[Need] = set()
    markings = {
        uuid.UUID(marking) for requirement in requirements for marking in requirement["markings"]
    }
    for requirement in requirements:
        for scope in requirement["scopes"]:
            dimension = uuid.UUID(scope["dimension_id"])
            keys = scope["acceptable_keys"]
            if keys:
                needs.update(Need(Action.REMOVE, dimension, uuid.UUID(key)) for key in keys)
            else:
                needs.add(Need(Action.REMOVE, dimension))
    rows = session.execute(
        text(
            f"SELECT id,dimension_id FROM access_keys WHERE {key_in_project('id', ':p')} "
            "AND id=ANY(:ids)"
        ),
        {"p": project, "ids": list(markings)},
    )
    mapping = {key: dimension for key, dimension in rows}
    if set(mapping) != markings:
        raise RuleError("An input clearance no longer belongs to this project")
    needs.update(Need(Action.REMOVE, mapping[key], key) for key in markings)
    return needs


def _serialize_needs(needs: set[Need]) -> list[dict[str, Any]]:
    return [
        {
            "action": need.action.value,
            "dimension_id": str(need.dimension_id),
            "key_id": str(need.key_id) if need.key_id else None,
        }
        for need in sorted(needs, key=str)
    ]


def _metadata(
    session: Session, project: uuid.UUID, rule: uuid.UUID, definition: AggregateReleaseDefinition
) -> dict[tuple[str, str], set[uuid.UUID]]:
    return {
        (source.kind.value, str(source.id)): set(
            session.scalars(
                text("SELECT tuple_id FROM lodge_aggregate_source_requirements(:p,:r,:kind,:id)"),
                {"p": project, "r": rule, "kind": source.kind.value, "id": source.id},
            )
        )
        for source in definition.sources
    }


def _capture(
    session: Session,
    project: uuid.UUID,
    rule: uuid.UUID,
    definition: AggregateReleaseDefinition,
    evidence: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    expected = {(source.kind.value, str(source.id)): source for source in definition.sources}
    observed = {(str(item["kind"]), str(item["id"])): item for item in evidence}
    if len(observed) != len(evidence) or set(observed) != set(expected):
        raise RuleError("Cohort evidence must cover each approved source exactly once")
    fingerprint = benchmark_selection_fingerprint(definition)
    metadata = _metadata(session, project, rule, definition)
    snapshots = []
    for key, source in expected.items():
        item = observed[key]
        if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("source_revision", ""))):
            raise RuleError("Cohort evidence requires the complete source revision digest")
        if item.get("selection_fingerprint") != fingerprint:
            raise RuleConflict("Cohort evidence does not match the saved benchmark selection")
        identifiers = {uuid.UUID(str(identifier)) for identifier in item["tuple_ids"]} | metadata[
            key
        ]
        requirements = _tuples(session, project, identifiers)
        snapshots.append(
            {
                **source.model_dump(mode="json"),
                "source_revision": item["source_revision"],
                "selection_fingerprint": fingerprint,
                "requirements": [requirements[identifier] for identifier in sorted(requirements)],
            }
        )
    return snapshots


def authorize_benchmark_approval(
    session: Session,
    project: uuid.UUID,
    rule: uuid.UUID,
    version: int,
    actor_id: uuid.UUID,
    *,
    lock: bool = False,
) -> BenchmarkAuthorization:
    """Admit an exact approval job before its cohort scan on the worker pool."""
    from backend.modules.permissions.data_access.aggregate_store import _validate

    current = _version(session, project, rule, version, lock=lock)
    if current["approved_at"] is not None:
        raise RuleConflict("This benchmark version is already approved")
    definition = AggregateReleaseDefinition.model_validate(current["definition"])
    actor = persisted_actor(session, project, actor_id)
    _validate(session, project, definition)
    metadata = _metadata(session, project, rule, definition)
    requirements = _tuples(session, project, set().union(*metadata.values()))
    needs = _audience_needs(session, project, definition)
    needs.update(_removal_needs(session, project, list(requirements.values())))
    require(session, project, actor, needs)
    return BenchmarkAuthorization(definition, actor, [], _serialize_needs(needs))


def approve_benchmark_from_evidence(
    session: Session,
    project: uuid.UUID,
    rule: uuid.UUID,
    version: int,
    actor_id: uuid.UUID,
    *,
    source_evidence: Sequence[Mapping[str, Any]],
) -> BenchmarkAuthorization:
    """The approval worker calls after scanning and rechecking exact source revisions.

    Its job's immutable requested_by is the accountable approver. All source
    tuples must describe the selected cohort, including row and property rules.
    The worker must keep revision locks/fences through this final transaction.
    """
    current = _version(session, project, rule, version, lock=True)
    if current["approved_at"] is not None:
        raise RuleConflict("This benchmark version is already approved")
    definition = AggregateReleaseDefinition.model_validate(current["definition"])
    actor = persisted_actor(session, project, actor_id)
    snapshots = _capture(session, project, rule, definition, source_evidence)
    needs = _audience_needs(session, project, definition)
    needs.update(
        _removal_needs(
            session,
            project,
            [requirement for source in snapshots for requirement in source["requirements"]],
        )
    )
    require(session, project, actor, needs)
    authority = _serialize_needs(needs)
    session.execute(
        text(
            "UPDATE access_aggregate_rule_versions SET approved_by=:actor,approved_at=now(),"
            "source_snapshot=CAST(:sources AS jsonb),authority_snapshot=CAST(:authority AS jsonb) "
            "WHERE rule_id=:rule AND version=:version AND approved_at IS NULL"
        ),
        {
            "actor": actor_id,
            "sources": json.dumps(snapshots),
            "authority": json.dumps(authority),
            "rule": rule,
            "version": version,
        },
    )
    return BenchmarkAuthorization(definition, actor, snapshots, authority)


def authorize_benchmark_execution(
    session: Session,
    project: uuid.UUID,
    rule: uuid.UUID,
    version: int,
    *,
    source_evidence: Sequence[Mapping[str, Any]] | None = None,
    lock: bool = True,
) -> BenchmarkAuthorization:
    """Revalidate before reading, then with complete revision evidence before publish."""
    current = _version(session, project, rule, version, lock=lock)
    if current["approved_at"] is None:
        raise RuleError("This benchmark version has not completed approval")
    actor = persisted_actor(session, project, current["approved_by"])
    definition = AggregateReleaseDefinition.model_validate(current["definition"])
    snapshots = current["source_snapshot"]
    approved = {(source["kind"], source["id"]): source for source in snapshots}
    metadata = _metadata(session, project, rule, definition)
    for key, ids in metadata.items():
        previous = approved.get(key)
        if previous is None or not ids <= {
            uuid.UUID(requirement["tuple_id"]) for requirement in previous["requirements"]
        }:
            raise RuleConflict("Source access changed. Save and approve a new benchmark version.")
    if source_evidence is not None:
        observed = _capture(session, project, rule, definition, source_evidence)
        for source in observed:
            previous = approved[(source["kind"], source["id"])]
            previous_ids = {requirement["tuple_id"] for requirement in previous["requirements"]}
            if (
                source["source_revision"] != previous.get("source_revision")
                or source["selection_fingerprint"] != previous.get("selection_fingerprint")
                or not {requirement["tuple_id"] for requirement in source["requirements"]}
                <= previous_ids
            ):
                raise RuleConflict(
                    "Source data or access changed. Save and approve a new benchmark version."
                )
    needs = {
        Need(
            Action(item["action"]),
            uuid.UUID(item["dimension_id"]),
            uuid.UUID(item["key_id"]) if item["key_id"] else None,
        )
        for item in current["authority_snapshot"]
    }
    needs.update(_audience_needs(session, project, definition))
    needs.update(
        _removal_needs(
            session,
            project,
            [requirement for source in snapshots for requirement in source["requirements"]],
        )
    )
    require(session, project, actor, needs)
    return BenchmarkAuthorization(definition, actor, snapshots, current["authority_snapshot"])
