"""Preview what a rule would change before it is saved.

A preview reads every record and person the rule could reach, so it runs in the
governance worker like an application does, but it changes nothing: values with
no key yet are counted as new rather than created.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.classification import (
    TRAVERSAL_BUDGET,
)
from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    key_in_project,
)
from backend.modules.permissions.data_access.evaluation import TraversalBudget, classify_record
from backend.modules.permissions.data_access.governance_records import principals_for
from backend.modules.permissions.data_access.governance_rules import PAGE, Progress
from backend.modules.permissions.data_access.grants import (
    desired_grants,
    enabled_grant_rules,
    existing_grants,
    source_of,
)
from backend.modules.permissions.data_access.principal_facts import principal_facts
from backend.modules.permissions.data_access.record_source import (
    RelatedLoader,
    describe,
    record_id,
    record_pages,
)
from backend.modules.permissions.data_access.rule_store import StoredRule, parse_rule, related_paths
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule, Scalar
from backend.modules.permissions.data_access.tuples import AccessRequirements, PrincipalGrants
from backend.modules.permissions.data_access.vocabulary import ValueNormalizer
from backend.modules.permissions.data_access.work import WorkItem

SAMPLES = 5
_PLACEHOLDER = uuid.UUID("5c1a1f6e-2b0d-4f0a-9a52-3d6f5a7b8c01")


class LookupResolver:
    """Resolves values to existing keys only; unseen values get a stable stand-in."""

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self._session = session
        self.unseen: set[tuple[uuid.UUID, str]] = set()
        self.display: dict[uuid.UUID, str] = {}
        self._normalize = ValueNormalizer(session, project_id)
        # Every (dimension, value) looked up so far, and its key when one exists.
        # A resolver serves one read-only evaluation, so a key read once stands.
        self._keys: dict[tuple[uuid.UUID, str], uuid.UUID | None] = {}

    def __call__(
        self, wanted: Mapping[uuid.UUID, tuple[Scalar, ...]]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        values = {
            dimension_id: [
                (self._normalize(dimension_id, value), str(value))
                for value in raw
                if str(value).strip()
            ]
            for dimension_id, raw in wanted.items()
        }
        self._load({(d, normalized) for d, pairs in values.items() for normalized, _ in pairs})
        return {
            dimension_id: frozenset(
                self._keys[(dimension_id, normalized)]
                or self.placeholder(dimension_id, normalized, value)
                for normalized, value in pairs
            )
            for dimension_id, pairs in values.items()
        }

    def _load(self, wanted: set[tuple[uuid.UUID, str]]) -> None:
        """Read the keys of every value not looked up yet, in one query."""
        missing = sorted(wanted - self._keys.keys())
        if not missing:
            return
        found = {
            (dimension_id, value): key_id
            for dimension_id, value, key_id in self._session.execute(
                text(
                    "SELECT k.dimension_id, k.value, k.id FROM access_keys k "
                    "JOIN unnest(CAST(:dimensions AS uuid[]), CAST(:values AS text[])) "
                    "AS w(dimension_id, value) "
                    "ON k.dimension_id = w.dimension_id AND k.value = w.value"
                ),
                {
                    "dimensions": [dimension_id for dimension_id, _ in missing],
                    "values": [value for _, value in missing],
                },
            )
        }
        for pair in missing:
            self._keys[pair] = found.get(pair)

    def placeholder(self, dimension_id: uuid.UUID, normalized: str, value: str) -> uuid.UUID:
        """The stable stand-in for a key that does not exist yet."""
        self.unseen.add((dimension_id, normalized))
        found = uuid.uuid5(_PLACEHOLDER, f"{dimension_id}:{normalized}")
        self.display[found] = f"{value.strip()} (new)"
        return found


def _signature(requirements: AccessRequirements) -> str:
    return json.dumps(requirements.canonical(), sort_keys=True)


def _existing_signatures(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> dict[tuple[str, uuid.UUID], str]:
    rows = session.execute(
        text(
            "SELECT c.target_kind, c.target_id, t.scope_requirements, t.markings "
            "FROM access_requirement_contributions c JOIN access_tuples t ON t.id = c.tuple_id "
            "WHERE c.project_id = :project AND c.source_kind = 'rule' AND c.source_id = :rule"
        ),
        {"project": project_id, "rule": rule_id},
    )
    return {
        (kind, target): json.dumps(
            {
                "scopes": sorted(scopes, key=lambda value: json.dumps(value, sort_keys=True)),
                "markings": sorted(str(marking) for marking in markings),
            },
            sort_keys=True,
        )
        for kind, target, scopes, markings in rows
    }


def _names(session: Session, project_id: uuid.UUID) -> dict[uuid.UUID, str]:
    names: dict[uuid.UUID, str] = {}
    for table, reach in (
        ("access_dimensions", dimension_in_project),
        ("access_keys", key_in_project),
    ):
        rows = session.execute(
            text(f"SELECT id, name FROM {table} WHERE {reach('id', ':project')}"),
            {"project": project_id},
        )
        names.update({identifier: name for identifier, name in rows})
    return names


def _all_grants(session: Session, project_id: uuid.UUID) -> dict[tuple[str, str], PrincipalGrants]:
    keys: dict[tuple[str, str], set[uuid.UUID]] = {}
    dimensions: dict[tuple[str, str], set[uuid.UUID]] = {}
    rows = session.execute(
        text(
            "SELECT principal_kind, principal_id, key_id, dimension_id "
            "FROM access_principal_grants WHERE project_id = :project"
        ),
        {"project": project_id},
    )
    for kind, principal, key, dimension in rows:
        keys.setdefault((kind, principal), set())
        dimensions.setdefault((kind, principal), set())
        if key:
            keys[(kind, principal)].add(key)
        if dimension:
            dimensions[(kind, principal)].add(dimension)
    return {
        who: PrincipalGrants(frozenset(keys[who]), frozenset(dimensions[who]), frozenset(keys[who]))
        for who in keys
    }


def preview_rule(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    assert item.project_id is not None
    project_id = item.project_id
    rule = parse_rule(item.payload["rule"])
    rule_id = uuid.UUID(item.payload["rule_id"]) if item.payload.get("rule_id") else None
    if isinstance(rule, ClassificationRule):
        return _preview_classification(
            session, project_id, rule, rule_id, progress, actor_id=item.requested_by
        )
    return _preview_grant(session, project_id, rule, rule_id)


def _preview_classification(
    session: Session,
    project_id: uuid.UUID,
    rule: ClassificationRule,
    rule_id: uuid.UUID | None,
    progress: Progress,
    *,
    actor_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    if rule.target == "table_rows":
        from backend.modules.permissions.data_access.table_row_access import preview_table_row_rule

        return preview_table_row_rule(
            session, project_id, rule, rule_id, progress, actor_id=actor_id
        )
    resolver = LookupResolver(session, project_id)
    before = _existing_signatures(session, project_id, rule_id) if rule_id else {}
    groups: dict[str, dict[str, Any]] = {}
    after: dict[tuple[str, uuid.UUID], str] = {}
    scanned = 0
    for kind in sorted(rule.selector.asset_kinds):
        for page in record_pages(
            session, project_id, kind, limit=PAGE, entity_types=rule.selector.entity_types
        ):
            from backend.modules.permissions.data_access.identifier_facts import (
                with_identifier_facts,
            )

            page = list(with_identifier_facts(session, project_id, kind, page, [rule]))
            related = RelatedLoader(session, project_id, page)
            related.warm(page, related_paths([rule]), limit=TRAVERSAL_BUDGET)
            for record in page:
                evaluated = classify_record(
                    [rule],
                    kind,
                    record,
                    resolve_keys=resolver,
                    related=related,
                    budget=TraversalBudget(TRAVERSAL_BUDGET),
                )
                from backend.modules.permissions.data_access.tuples import combine_requirements

                requirement = combine_requirements(
                    [evaluated.record, *evaluated.properties.values()]
                )
                if requirement.is_open:
                    continue
                signature = _signature(requirement)
                after[(kind.value, record_id(record))] = signature
                group = groups.setdefault(
                    signature, {"requirement": requirement, "records": 0, "samples": []}
                )
                group["records"] += 1
                if len(group["samples"]) < SAMPLES:
                    group["samples"].append(describe(record))
            scanned += len(page)
            if not progress.step(scanned):
                return {"cancelled": True}
    grants = _all_grants(session, project_id)
    names = {**_names(session, project_id), **resolver.display}
    shown = sorted(groups.values(), key=lambda group: -group["records"])
    return {
        "kind": "classification",
        "scanned": scanned,
        "matching": len(after),
        "added": sum(1 for target in after if target not in before),
        "removed": sum(1 for target in before if target not in after),
        "changed": sum(
            1 for target, sig in after.items() if target in before and before[target] != sig
        ),
        "unseen_values": len(resolver.unseen),
        "groups_total": len(groups),
        "groups": [
            {
                "scopes": [
                    {
                        "dimension": names.get(scope.dimension_id, "unknown"),
                        "keys": sorted(names.get(key, "new key") for key in scope.acceptable_keys),
                    }
                    for scope in group["requirement"].scopes
                ],
                "markings": sorted(
                    names.get(marking, "marking") for marking in group["requirement"].markings
                ),
                "records": group["records"],
                "people": sum(1 for held in grants.values() if held.permits(group["requirement"])),
                "samples": group["samples"],
            }
            for group in shown
        ],
    }


def _preview_grant(
    session: Session, project_id: uuid.UUID, rule: GrantRule, rule_id: uuid.UUID | None
) -> dict[str, Any]:
    from datetime import datetime, timezone

    existing_rules = [r for r in enabled_grant_rules(session, project_id) if r.id != rule_id]
    candidate = StoredRule(
        id=rule_id or uuid.uuid4(),
        project_id=project_id,
        kind="grant",
        name="preview",
        enabled=True,
        rule=rule,
        managed_for=None,
        version=1,
        created_by=None,
        updated_by=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    resolver = LookupResolver(session, project_id)
    names = _names(session, project_id)
    gaining: list[dict[str, Any]] = []
    losing: list[dict[str, Any]] = []
    holding = 0
    for kind, principal in principals_for(session, project_id, existing_rules + [candidate]):
        facts = principal_facts(
            session,
            project_id,
            kind,
            principal,
            include_project_authority=(
                rule.selector.required_capability is not None
                or rule.selector.role_scope == "project"
            ),
        )
        desired = desired_grants(session, project_id, facts, [candidate], resolver)
        names.update(resolver.display)
        now_keys, now_dims = desired.get(source_of(candidate), (frozenset(), frozenset()))
        was_keys, was_dims = (
            existing_grants(session, project_id, kind, principal).get(
                source_of(candidate), (frozenset(), frozenset())
            )
            if rule_id
            else (frozenset(), frozenset())
        )
        holding += 1 if (now_keys or now_dims) else 0
        if (now_keys - was_keys) or (now_dims - was_dims):
            gaining.append(
                _change(kind, principal, now_keys - was_keys, now_dims - was_dims, names)
            )
        if (was_keys - now_keys) or (was_dims - now_dims):
            losing.append(_change(kind, principal, was_keys - now_keys, was_dims - now_dims, names))
    return {
        "kind": "grant",
        "holding": holding,
        "gaining_total": len(gaining),
        "losing_total": len(losing),
        "gaining": gaining,
        "losing": losing,
        "unseen_values": len(resolver.unseen),
    }


def _change(
    kind: str,
    principal: str,
    keys: frozenset[uuid.UUID],
    dimensions: frozenset[uuid.UUID],
    names: Mapping[uuid.UUID, str],
) -> dict[str, Any]:
    return {
        "principal_kind": kind,
        "principal_id": principal,
        "keys": sorted(names.get(key, "new key") for key in keys),
        "dimensions": sorted(names.get(dimension, "dimension") for dimension in dimensions),
    }
