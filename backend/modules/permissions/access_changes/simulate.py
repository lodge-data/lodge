"""Who would see what if a drafted access change were applied.

The preview reads the live project once and builds two pictures of the same
records and people. "Before" is exactly what the access tables hold now.
"After" replaces only what the change touches: the contributions of the rules
it creates, edits or deletes, and the grants of those rules and of the people
whose roles or linked records it changes. Everything else is carried over
unchanged, so the difference between the pictures is the change and nothing
else.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes.draft_state import DraftKeys, DraftState
from backend.modules.permissions.access_changes.language import (
    Names,
    grant_reason,
    plural,
)
from backend.modules.permissions.access_changes.model import (
    AccessModel,
    Group,
    Person,
    requirement_from_tuple,
)
from backend.modules.permissions.data_access.classification import TRAVERSAL_BUDGET
from backend.modules.permissions.data_access.evaluation import (
    PrincipalFacts,
    TraversalBudget,
    classify_record,
    evaluate_grant_rule,
)
from backend.modules.permissions.data_access.governance_rules import PAGE, Progress
from backend.modules.permissions.data_access.grants import desired_grants
from backend.modules.permissions.data_access.identifier_facts import with_identifier_facts
from backend.modules.permissions.data_access.input_approvals import input_review_required
from backend.modules.permissions.data_access.principal_facts import (
    principal_facts,
    principal_is_active,
)
from backend.modules.permissions.data_access.record_source import (
    RelatedLoader,
    record_id,
    record_name,
    record_pages,
    table_of,
)
from backend.modules.permissions.data_access.rule_store import StoredRule, related_paths
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule
from backend.modules.permissions.data_access.tuples import (
    AccessRequirements,
    combine_requirements,
)


@dataclass(frozen=True)
class Scope:
    """Which records a preview counts: those any rule touching the change can restrict."""

    groups: list[Group]


@dataclass(frozen=True)
class RuleMatches:
    """Per changed classification rule: records it restricts, and those it closes to everyone.

    A record is closed when the rule finds no value for one of its scopes there,
    so the scope accepts no key and nobody can open the record.
    """

    restricted: dict[uuid.UUID, int]
    closed: dict[uuid.UUID, int]


def _rule_dimensions(rule: ClassificationRule | GrantRule) -> set[uuid.UUID]:
    found = {scope.dimension_id for scope in rule.scopes}
    if isinstance(rule, ClassificationRule):
        found |= set(rule.markings)
    else:
        found |= set(rule.clearances)
    return found


def entity_types(rule: ClassificationRule) -> list[str | None]:
    """The entity types a rule selects, or ``[None]`` for every type of its kinds."""
    selected: list[str | None] = [*sorted(rule.selector.entity_types)]
    return selected or [None]


def record_groups(rules: Iterable[ClassificationRule], names: Names) -> list[Group]:
    """Every kind of record these rules restrict, typed groups first.

    A record counts once, in its most specific group.
    """
    groups: dict[str, Group] = {}
    for rule in rules:
        if rule.target != "record":
            continue
        for kind in sorted(kind.value for kind in rule.selector.asset_kinds):
            for entity_type in entity_types(rule):
                singular = names.type_name(entity_type, kind)
                key = f"{kind}:{entity_type or '*'}"
                groups[key] = Group(key, kind, entity_type, singular, plural(singular))
    return sorted(groups.values(), key=lambda group: (group.entity_type is None, group.key))


def preview_scope(
    before: list[StoredRule], state: DraftState, names: Names, *, facts_changed: bool
) -> Scope:
    """Record groups whose access the change can move.

    A changed rule touches its own dimensions. A change to roles, members or
    linked records touches every dimension a grant rule hands out.
    """
    changed = state.changed_rule_ids
    every = [*before, *state.rules]
    touched: set[uuid.UUID] = set()
    for stored in every:
        if stored.id in changed or (facts_changed and isinstance(stored.rule, GrantRule)):
            touched |= _rule_dimensions(stored.rule)
    return Scope(
        record_groups(
            [
                stored.rule
                for stored in every
                if isinstance(stored.rule, ClassificationRule)
                and (stored.id in changed or _rule_dimensions(stored.rule) & touched)
            ],
            names,
        )
    )


def _live_requirements(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, AccessRequirements | None], dict[uuid.UUID, list[Any]]]:
    """Each record's effective requirement, and its own whole-record contributions."""
    effective: dict[uuid.UUID, AccessRequirements | None] = {}
    for rid, scopes, markings in session.execute(
        text(
            f"SELECT r.id, t.scope_requirements, t.markings FROM {table_of(kind)} r "
            "LEFT JOIN access_tuples t ON t.id = r.access_tuple_id WHERE r.id = ANY(:ids)"
        ),
        {"ids": ids},
    ).all():
        effective[rid] = None if scopes is None else requirement_from_tuple(scopes, markings)
    contributions: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for rid, source_kind, source_id, scopes, markings in session.execute(
        text(
            "SELECT r.id, c.source_kind, c.source_id, t.scope_requirements, t.markings "
            f"FROM {table_of(kind)} r "
            "LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = :project "
            "AND i.asset_kind = :kind AND i.asset_id = r.id "
            "JOIN access_requirement_contributions c ON c.project_id = :project "
            "AND c.target_kind = :kind AND c.target_id = coalesce(i.logical_asset_id, r.id) "
            "AND c.property_name IS NULL "
            "JOIN access_tuples t ON t.id = c.tuple_id WHERE r.id = ANY(:ids)"
        ),
        {"project": project_id, "kind": kind.value, "ids": ids},
    ).all():
        contributions[rid].append(
            (source_kind, source_id, requirement_from_tuple(scopes, markings))
        )
    return effective, contributions


def _after_requirement(
    live: AccessRequirements | None,
    contributions: list[Any],
    changed: frozenset[uuid.UUID],
    added: AccessRequirements,
) -> AccessRequirements:
    """Take out what only the changed rules required, then add what they require now."""
    current = live or AccessRequirements()
    removed = combine_requirements(
        requirement
        for kind, source, requirement in contributions
        if kind == "rule" and source in changed
    )
    kept = combine_requirements(
        requirement
        for kind, source, requirement in contributions
        if not (kind == "rule" and source in changed)
    )
    scopes = (current.scopes - (removed.scopes - kept.scopes)) | added.scopes
    markings = (current.markings - (removed.markings - kept.markings)) | added.markings
    return AccessRequirements(frozenset(scopes), frozenset(markings))


def build_records(
    session: Session,
    project_id: uuid.UUID,
    scope: Scope,
    state: DraftState | None,
    resolver: DraftKeys | None,
    progress: Progress | None,
) -> tuple[AccessModel, AccessModel, RuleMatches] | None:
    """Before and after record requirements for every record in scope, and rule matches."""
    before, after = AccessModel(), AccessModel()
    matches: dict[uuid.UUID, int] = defaultdict(int)
    closed: dict[uuid.UUID, int] = defaultdict(int)
    changed_rules = (
        [
            stored
            for stored in state.rules
            if stored.id in state.changed_rule_ids
            and stored.enabled
            and isinstance(stored.rule, ClassificationRule)
            and stored.rule.target == "record"
        ]
        if state
        else []
    )
    seen: set[uuid.UUID] = set()
    scanned = 0
    for group in scope.groups:
        before.groups[group.key] = after.groups[group.key] = group
        kind = AssetKind(group.asset_kind)
        types = [group.entity_type] if group.entity_type else []
        for page in record_pages(session, project_id, kind, limit=PAGE, entity_types=types):
            page = [record for record in page if record_id(record) not in seen]
            if not page:
                continue
            ids = [record_id(record) for record in page]
            seen.update(ids)
            live, contributions = _live_requirements(session, project_id, kind, ids)
            if changed_rules:
                page = list(
                    with_identifier_facts(
                        session,
                        project_id,
                        kind,
                        page,
                        [r.rule for r in changed_rules if isinstance(r.rule, ClassificationRule)],
                    )
                )
            related = RelatedLoader(session, project_id, page)
            related.warm(
                page, related_paths([r.rule for r in changed_rules]), limit=TRAVERSAL_BUDGET
            )
            for record in page:
                rid = record_id(record)
                name = record_name(record) or str(rid)
                before.add_record(str(rid), name, group.key, live.get(rid))
                if state is None:
                    continue
                added: list[AccessRequirements] = []
                for stored in changed_rules:
                    assert isinstance(stored.rule, ClassificationRule) and resolver is not None
                    requirement = classify_record(
                        [stored.rule],
                        kind,
                        record,
                        resolve_keys=resolver,
                        related=related,
                        budget=TraversalBudget(TRAVERSAL_BUDGET),
                    ).record
                    if not requirement.is_open:
                        matches[stored.id] += 1
                        added.append(requirement)
                    if requirement.opens_to_nobody:
                        closed[stored.id] += 1
                after.add_record(
                    str(rid),
                    name,
                    group.key,
                    _after_requirement(
                        live.get(rid),
                        contributions.get(rid, []),
                        state.changed_rule_ids,
                        combine_requirements(added),
                    ),
                )
            scanned += len(page)
            if progress is not None and not progress.step(scanned):
                return None
    return before, after, RuleMatches(dict(matches), dict(closed))


def live_grants(
    session: Session, project_id: uuid.UUID
) -> dict[str, list[tuple[uuid.UUID | None, uuid.UUID | None, str, uuid.UUID | None]]]:
    rows: dict[str, list[Any]] = defaultdict(list)
    for kind, principal, key, dimension, source_kind, source_id in session.execute(
        text(
            "SELECT principal_kind, principal_id, key_id, dimension_id, source_kind, source_id "
            "FROM access_principal_grants WHERE project_id = :project"
        ),
        {"project": project_id},
    ).all():
        rows[f"{kind}:{principal}"].append((key, dimension, source_kind, source_id))
    return rows


def attach_live_grants(
    model: AccessModel,
    people: dict[str, Person],
    grants: dict[str, list[Any]],
    rules: dict[uuid.UUID, StoredRule],
    names: Names,
) -> None:
    for ref, person in people.items():
        copy = person.bare()
        for key, dimension, _, source_id in grants.get(ref, []):
            hold_grant(copy, rules.get(source_id) if source_id else None, names, key, dimension)
        model.people[ref] = copy


def hold_grant(
    person: Person,
    stored: StoredRule | None,
    names: Names,
    key: uuid.UUID | None,
    dimension: uuid.UUID | None,
) -> None:
    rule = stored.rule if stored and isinstance(stored.rule, GrantRule) else None
    if dimension is not None:
        reason = grant_reason(
            rule, names, person=person.name, dimension_id=dimension, whole_dimension=True
        )
        person.dimensions.setdefault(dimension, reason)
    if key is not None:
        scope_dimension = _key_dimension(rule, names, key)
        reason = grant_reason(
            rule, names, person=person.name, dimension_id=scope_dimension, whole_dimension=False
        )
        person.keys.setdefault(key, reason)


def _key_dimension(rule: GrantRule | None, names: Names, key: uuid.UUID) -> uuid.UUID:
    """The dimension a held key belongs to, as far as the reason needs to know."""
    dimension = names.key_dimensions.get(key)
    if dimension is not None:
        return dimension
    scopes = [scope.dimension_id for scope in rule.scopes] if rule else []
    return scopes[0] if len(scopes) == 1 else key


def after_people(
    session: Session,
    project_id: uuid.UUID,
    people: dict[str, Person],
    grants: dict[str, list[Any]],
    before_rules: list[StoredRule],
    state: DraftState,
    resolver: DraftKeys,
) -> tuple[dict[str, Person], dict[uuid.UUID, set[str]]]:
    """Each person's keys after the change, with reasons, and who each after rule reaches."""
    after_grant_rules = [
        stored for stored in state.rules if stored.enabled and isinstance(stored.rule, GrantRule)
    ]
    grant_rule_ids = {
        stored.id for stored in [*before_rules, *state.rules] if isinstance(stored.rule, GrantRule)
    }
    by_id = {stored.id: stored for stored in state.rules}
    needs_authority = any(
        isinstance(stored.rule, GrantRule)
        and (
            stored.rule.selector.required_capability is not None
            or stored.rule.selector.role_scope == "project"
        )
        for stored in after_grant_rules
    )
    result: dict[str, Person] = {}
    holders: dict[uuid.UUID, set[str]] = defaultdict(set)
    for ref, person in people.items():
        who = (person.kind, person.principal_id)
        recomputed = who in state.facts
        copy = person.bare()
        for key, dimension, _, source_id in grants.get(ref, []):
            if source_id in state.changed_rule_ids or (recomputed and source_id in grant_rule_ids):
                continue
            hold_grant(
                copy, by_id.get(source_id) if source_id else None, state.names, key, dimension
            )
        rules = (
            after_grant_rules
            if recomputed
            else [stored for stored in after_grant_rules if stored.id in state.changed_rule_ids]
        )
        if rules:
            facts = (
                state.facts[who]
                if recomputed
                else (
                    principal_facts(
                        session, project_id, *who, include_project_authority=needs_authority
                    )
                    if principal_is_active(session, project_id, *who)
                    else None
                )
            )
            if facts is not None:
                for stored in rules:
                    keys, dimensions = _grant(session, project_id, stored, facts, state, resolver)
                    if keys or dimensions:
                        holders[stored.id].add(ref)
                    for key in keys:
                        hold_grant(copy, stored, state.names, key, None)
                    for dimension in dimensions:
                        hold_grant(copy, stored, state.names, None, dimension)
        result[ref] = copy
    return result, dict(holders)


def _grant(
    session: Session,
    project_id: uuid.UUID,
    stored: StoredRule,
    facts: PrincipalFacts,
    state: DraftState,
    resolver: DraftKeys,
) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
    """What one after rule gives one person.

    Approving the change approves the inputs of the rules it changes, and of
    every linked-record rule when it changes links, so those rules read their
    inputs as approved. A rule whose approvals the change withdraws reads only
    the approvals left. Other rules keep their live approvals.
    """
    rule = stored.rule
    assert isinstance(rule, GrantRule)
    withdrawn = state.inputs_revoked.get(stored.id)
    approved_by_change = (
        withdrawn is None
        and input_review_required(rule)
        and (
            stored.id in state.changed_rule_ids
            or (state.links_changed and rule.selector.source == "linked_entity")
        )
    )
    if approved_by_change:
        held = evaluate_grant_rule(
            rule,
            facts,
            resolve_keys=resolver,
            related=RelatedLoader(session, project_id, facts.linked_records),
            budget=TraversalBudget(TRAVERSAL_BUDGET),
        )
        return held.keys | held.clearances, held.dimensions
    desired = desired_grants(
        session, project_id, facts, [stored], resolver, withdrawn=withdrawn or frozenset()
    )
    keys, dimensions = next(iter(desired.values()), (frozenset(), frozenset()))
    return keys, dimensions
