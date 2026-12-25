"""Compute what each person holds from grant rules and write it as principal grants.

Every grant row names the rule that produced it, so the People page can say why
someone holds a key. A person's visible tuples are refreshed by the database as
their grant rows change.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.modules.permissions.data_access.evaluation import (
    KeyResolver as ResolveKeys,
)
from backend.modules.permissions.data_access.evaluation import (
    PrincipalFacts,
    TraversalBudget,
    evaluate_grant_rule,
)
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.principal_facts import (
    principal_facts,
    principal_is_active,
)
from backend.modules.permissions.data_access.record_source import RelatedLoader
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules
from backend.modules.permissions.data_access.rules import GrantRule
from backend.modules.permissions.data_access.store import replace_principal_grant_sources
from backend.modules.permissions.data_access.tuples import PrincipalGrants

TRAVERSAL_BUDGET = 50_000
_SOURCE_KIND = {
    "direct": "direct",
    "role": "role",
    "group": "group",
    "claim": "claim",
    "linked_entity": "relationship",
    "capability": "role",
}
GrantSource = tuple[str, uuid.UUID]
GrantContent = tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]


@dataclass(frozen=True)
class GrantChange:
    added_keys: frozenset[uuid.UUID]
    removed_keys: frozenset[uuid.UUID]
    added_dimensions: frozenset[uuid.UUID]
    removed_dimensions: frozenset[uuid.UUID]

    @property
    def empty(self) -> bool:
        return not (
            self.added_keys or self.removed_keys or self.added_dimensions or self.removed_dimensions
        )


def enabled_grant_rules(session: Session, project_id: uuid.UUID) -> list[StoredRule]:
    return [
        rule
        for rule in list_rules(session, project_id)
        if rule.enabled and isinstance(rule.rule, GrantRule)
    ]


def source_of(rule: StoredRule) -> GrantSource:
    assert isinstance(rule.rule, GrantRule)
    return _SOURCE_KIND[rule.rule.selector.source], rule.id


def desired_grants(
    session: Session,
    project_id: uuid.UUID,
    facts: PrincipalFacts,
    rules: Sequence[StoredRule],
    resolver: ResolveKeys,
    *,
    withdrawn: frozenset[uuid.UUID] = frozenset(),
) -> dict[GrantSource, GrantContent]:
    """What each enabled grant rule gives this principal, keyed by (source kind, rule id).

    ``withdrawn`` names input approvals to leave out, so a drafted withdrawal
    is previewed through the same admission it will have once applied.
    """
    desired: dict[GrantSource, GrantContent] = {}
    for stored in rules:
        assert isinstance(stored.rule, GrantRule)
        from backend.modules.permissions.data_access.input_approvals import approval_admitter

        admitted = approval_admitter(session, stored, withdrawn=withdrawn)

        trusted_facts = replace(
            facts, linked_records=tuple(admitted("entity", facts.linked_records))
        )
        related = RelatedLoader(session, project_id, trusted_facts.linked_records, admit=admitted)
        grants: PrincipalGrants = evaluate_grant_rule(
            stored.rule,
            trusted_facts,
            resolve_keys=resolver,
            related=related,
            budget=TraversalBudget(TRAVERSAL_BUDGET),
        )
        content = (grants.keys | grants.clearances, grants.dimensions)
        if content[0] or content[1]:
            desired[source_of(stored)] = content
    return desired


def existing_grants(
    session: Session, project_id: uuid.UUID, kind: str, principal_id: str
) -> dict[GrantSource, GrantContent]:
    keys: dict[GrantSource, set[uuid.UUID]] = {}
    dimensions: dict[GrantSource, set[uuid.UUID]] = {}
    rows = session.execute(
        text(
            "SELECT source_kind, source_id, key_id, dimension_id FROM access_principal_grants "
            "WHERE project_id = :project AND principal_kind = :kind AND principal_id = :id"
        ),
        {"project": project_id, "kind": kind, "id": principal_id},
    )
    for source_kind, source_id, key_id, dimension_id in rows:
        source = (source_kind, source_id)
        keys.setdefault(source, set())
        dimensions.setdefault(source, set())
        if key_id is not None:
            keys[source].add(key_id)
        if dimension_id is not None:
            dimensions[source].add(dimension_id)
    return {source: (frozenset(keys[source]), frozenset(dimensions[source])) for source in keys}


def refresh_principal(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    principal_id: str,
    rules: Sequence[StoredRule],
    resolver: KeyResolver,
) -> GrantChange:
    """Make the principal's grants from these rules exactly what the rules give them now.

    Grants written by other means (another feature's own source id) are untouched.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    # Reload after acquiring the same transaction lock as input invalidation.
    # A worker that started before a revocation cannot reintroduce its old grant.
    rules = enabled_grant_rules(session, project_id)
    desired = (
        desired_grants(
            session,
            project_id,
            principal_facts(
                session,
                project_id,
                kind,
                principal_id,
                include_project_authority=any(
                    isinstance(stored.rule, GrantRule)
                    and (
                        stored.rule.selector.required_capability is not None
                        or stored.rule.selector.role_scope == "project"
                    )
                    for stored in rules
                ),
            ),
            rules,
            resolver,
        )
        if principal_is_active(session, project_id, kind, principal_id)
        else {}
    )
    managed = {stored.id for stored in rules}
    current = {
        source: content
        for source, content in existing_grants(session, project_id, kind, principal_id).items()
        if source[1] in managed
    }
    principal = AccessPrincipal(kind, principal_id)  # type: ignore[arg-type]
    before_keys = frozenset(key for keys, _ in current.values() for key in keys)
    before_dims = frozenset(dim for _, dims in current.values() for dim in dims)
    replace_principal_grant_sources(
        session,
        project_id,
        principal,
        {
            source: desired.get(source, (frozenset(), frozenset()))
            for source in set(current) | set(desired)
            if current.get(source) != desired.get(source)
        },
    )
    after_keys = frozenset(key for keys, _ in desired.values() for key in keys)
    after_dims = frozenset(dim for _, dims in desired.values() for dim in dims)
    return GrantChange(
        after_keys - before_keys,
        before_keys - after_keys,
        after_dims - before_dims,
        before_dims - after_dims,
    )
