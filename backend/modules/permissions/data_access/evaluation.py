"""Evaluate validated rules against complete, server-supplied records and identities."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rules import (
    AccessOperation,
    AlternativeValues,
    ClaimValues,
    ClassificationRule,
    ConstantValues,
    FieldPredicate,
    FieldValues,
    GrantRule,
    IdentifierValues,
    RecordIdentity,
    RelatedValues,
    RelationshipStep,
    Scalar,
)
from backend.modules.permissions.data_access.tuples import (
    AccessRequirements,
    PrincipalGrants,
    ScopeRequirement,
    combine_requirements,
)

Record = Mapping[str, Any]
KeyResolver = Callable[
    [Mapping[uuid.UUID, tuple[Scalar, ...]]], Mapping[uuid.UUID, frozenset[uuid.UUID]]
]
RelatedRecords = Callable[[tuple[Record, ...], RelationshipStep], Iterable[Record]]
_MISSING = object()


def _field_value(record: Record, path: tuple[str, ...]) -> Any:
    value: Any = record
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return _MISSING
        value = value[key]
    return value


def field_values(record: Record, path: tuple[str, ...]) -> tuple[Scalar, ...]:
    value = _field_value(record, path)
    values = value if isinstance(value, (list, tuple)) else (value,)
    if any(
        not (type(item) in {str, int, bool} or (type(item) is float and math.isfinite(item)))
        for item in values
    ):
        return ()
    return tuple(values)


def predicate_matches(record: Record, predicate: FieldPredicate) -> bool:
    if predicate.operator == "exists":
        value = _field_value(record, predicate.path)
        return value is not _MISSING and value is not None
    actual = field_values(record, predicate.path)
    matches = any(
        value == expected and isinstance(value, bool) == isinstance(expected, bool)
        for value in actual
        for expected in predicate.values
    )
    return not matches if predicate.operator == "not_in" else matches


@dataclass
class TraversalBudget:
    maximum: int
    visited: int = 0

    def __post_init__(self) -> None:
        if self.maximum < 1:
            raise ValueError("access rule evaluation budget must be positive")

    def consume(self) -> None:
        self.visited += 1
        if self.visited > self.maximum:
            raise ValueError("access rule relationship traversal exceeded its evaluation budget")


def expression_values(
    expression: ConstantValues
    | FieldValues
    | RecordIdentity
    | ClaimValues
    | RelatedValues
    | IdentifierValues,
    records: tuple[Record, ...],
    claims: Record,
    related: RelatedRecords,
    budget: TraversalBudget,
) -> tuple[Scalar, ...]:
    if isinstance(expression, ConstantValues):
        return expression.values
    if isinstance(expression, ClaimValues):
        return field_values(claims, expression.path)
    if isinstance(expression, RecordIdentity):
        # A branch's working copy is the record it copies. Named by its own row id,
        # it would ask for a key nobody holds, and Main's record with it.
        return tuple(
            str(record.get("_access_logical_id") or record["id"])
            for record in records
            if record.get("id") is not None
        )
    if isinstance(expression, IdentifierValues):
        return tuple(
            expression.key_prefix + str(value)
            for record in records
            for value in field_values(record, ("_access_identifiers", str(expression.namespace_id)))
        )
    if isinstance(expression, FieldValues):
        values = tuple(
            value for record in records for value in field_values(record, expression.path)
        )
        if expression.identity_namespace is None:
            return (
                tuple(expression.key_prefix + str(value) for value in values)
                if expression.key_prefix
                else values
            )
        from backend.modules.ontology.identity_resolution.types_identifiers import (
            normalize_identifier_value,
        )

        normalized: list[str] = []
        for record in records:
            raw = _field_value(record, expression.path)
            for value in raw if isinstance(raw, (list, tuple)) else (raw,):
                if value is _MISSING or value is None or isinstance(value, (dict, list, tuple)):
                    continue
                try:
                    normalized.append(
                        normalize_identifier_value(expression.identity_namespace, value)
                    )
                except ValueError:
                    continue
        return tuple(expression.key_prefix + value for value in normalized)
    current = records
    for step in expression.path:
        next_records: dict[tuple[str, str], Record] = {}
        for record in related(current, step):
            budget.consume()
            key = (str(record["asset_kind"]), str(record["id"]))
            if key not in next_records:
                next_records[key] = record
        current = tuple(next_records.values())
        if not current:
            break
    return expression_values(expression.value, current, claims, related, budget)


def _option_alternatives(
    dimension_id: uuid.UUID,
    values: AlternativeValues,
    record: Record,
    resolve_keys: KeyResolver,
    related: RelatedRecords,
    budget: TraversalBudget,
) -> list[frozenset[uuid.UUID]]:
    """Each complete key set that admits a record: an ``all`` option needs every
    key it names; each key of an ``any`` option admits on its own."""
    alternatives: list[frozenset[uuid.UUID]] = []
    single_keys: set[uuid.UUID] = set()
    for option in values.any_of:
        option_keys: set[uuid.UUID] = set()
        for expression in option.all_of:
            found = expression_values(expression, (record,), {}, related, budget)
            keys = resolve_keys({dimension_id: found}).get(dimension_id, frozenset())
            if not keys and option.match == "all":
                break
            option_keys.update(keys)
        else:
            if option.match == "any":
                single_keys.update(option_keys)
            else:
                alternatives.append(frozenset(option_keys))
    alternatives.extend(frozenset({key}) for key in single_keys)
    return alternatives


@dataclass(frozen=True)
class ClassificationResult:
    record: AccessRequirements
    properties: Mapping[str, AccessRequirements]


def classify_record(
    rules: Iterable[ClassificationRule],
    kind: AssetKind,
    record: Record,
    *,
    resolve_keys: KeyResolver,
    related: RelatedRecords,
    budget: TraversalBudget,
    operation: AccessOperation | None = "read",
) -> ClassificationResult:
    root: list[AccessRequirements] = []
    properties: dict[str, list[AccessRequirements]] = {}
    for rule in rules:
        if operation is not None and operation not in rule.operations:
            continue
        if kind not in rule.selector.asset_kinds:
            continue
        type_name = record.get("entity_type") or record.get("relationship_type")
        if rule.selector.entity_types and type_name not in rule.selector.entity_types:
            continue
        if not all(predicate_matches(record, condition) for condition in rule.selector.conditions):
            continue
        # Separate bindings remain independent clauses even in one dimension.
        clauses: list[ScopeRequirement] = []
        for binding in rule.scopes:
            if isinstance(binding.values, AlternativeValues):
                alternatives = _option_alternatives(
                    binding.dimension_id, binding.values, record, resolve_keys, related, budget
                )
                from backend.modules.permissions.data_access.scope_alternatives import (
                    alternative_clauses,
                )

                clauses.extend(
                    ScopeRequirement(binding.dimension_id, keys)
                    for keys in alternative_clauses(alternatives, budget)
                )
                continue
            values = expression_values(binding.values, (record,), {}, related, budget)
            keys = resolve_keys({binding.dimension_id: values}).get(
                binding.dimension_id, frozenset()
            )
            if binding.match == "all" and keys:
                clauses.extend(
                    ScopeRequirement(binding.dimension_id, frozenset({key})) for key in keys
                )
            else:
                clauses.append(ScopeRequirement(binding.dimension_id, keys))
        requirements = AccessRequirements(frozenset(clauses), rule.markings)
        if rule.properties:
            for name in rule.properties:
                properties.setdefault(name, []).append(requirements)
        else:
            root.append(requirements)
    return ClassificationResult(
        combine_requirements(root),
        {name: combine_requirements(values) for name, values in properties.items()},
    )


@dataclass(frozen=True)
class PrincipalFacts:
    kind: str
    principal_id: str
    roles: frozenset[uuid.UUID] = frozenset()
    groups: frozenset[uuid.UUID] = frozenset()
    verified_claims: Record = field(default_factory=dict)
    linked_records: tuple[Record, ...] = ()
    project_roles: frozenset[uuid.UUID] = frozenset()
    capabilities: frozenset[str] = frozenset()


def evaluate_grant_rule(
    rule: GrantRule,
    principal: PrincipalFacts,
    *,
    resolve_keys: KeyResolver,
    related: RelatedRecords,
    budget: TraversalBudget,
) -> PrincipalGrants:
    selector = rule.selector
    matches = {
        "direct": selector.principal_kind == principal.kind
        and selector.principal_id == principal.principal_id,
        "role": selector.selector_id
        in (principal.project_roles if selector.role_scope == "project" else principal.roles),
        "group": selector.selector_id in principal.groups,
        "claim": bool(principal.verified_claims)
        and (
            selector.claim_condition is None
            or predicate_matches(principal.verified_claims, selector.claim_condition)
        ),
        "linked_entity": bool(principal.linked_records),
        "capability": selector.required_capability in principal.capabilities,
    }[selector.source]
    if not matches or (
        selector.required_capability is not None
        and selector.required_capability not in principal.capabilities
    ):
        return PrincipalGrants()
    keys: set[uuid.UUID] = set()
    dimensions: set[uuid.UUID] = set()
    for scope in rule.scopes:
        if scope.whole_dimension:
            dimensions.add(scope.dimension_id)
        else:
            assert scope.values is not None
            values = expression_values(
                scope.values, principal.linked_records, principal.verified_claims, related, budget
            )
            keys.update(
                resolve_keys({scope.dimension_id: values}).get(scope.dimension_id, frozenset())
            )
    return PrincipalGrants(frozenset(keys), frozenset(dimensions), rule.clearances)
