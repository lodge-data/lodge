"""Validated, data-only classification and principal grant rules."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

from backend.core.authz.capabilities import PROJECT_CAPABILITIES, Capability
from backend.modules.assets.types import AssetKind

Scalar = StrictStr | StrictInt | StrictFloat | StrictBool
PropertyPath = Annotated[tuple[str, ...], Field(min_length=1, max_length=32)]
AccessOperation = Literal["read", "write", "export", "embed", "agent", "aggregate"]
ALL_OPERATIONS: frozenset[AccessOperation] = frozenset(
    {"read", "write", "export", "embed", "agent", "aggregate"}
)


class RuleValue(BaseModel):
    model_config = {"extra": "forbid", "frozen": True, "allow_inf_nan": False}


class ConstantValues(RuleValue):
    source: Literal["constant"] = "constant"
    values: Annotated[tuple[Scalar, ...], Field(min_length=1)]


class FieldValues(RuleValue):
    source: Literal["field"] = "field"
    path: PropertyPath
    identity_namespace: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    key_prefix: Annotated[str, Field(max_length=128)] = ""


class IdentifierValues(RuleValue):
    source: Literal["identifier"] = "identifier"
    namespace_id: uuid.UUID
    key_prefix: Annotated[str, Field(max_length=128)] = ""


class RecordIdentity(RuleValue):
    source: Literal["record_id"] = "record_id"


class ClaimValues(RuleValue):
    source: Literal["claim"] = "claim"
    path: PropertyPath


class RelationshipStep(RuleValue):
    domain: Literal["entity", "lineage"] = "entity"
    relationship_type: Annotated[str, Field(min_length=1)]
    direction: Literal["outgoing", "incoming"]


class RelatedValues(RuleValue):
    source: Literal["related"] = "related"
    path: Annotated[tuple[RelationshipStep, ...], Field(min_length=1, max_length=8)]
    value: Annotated[FieldValues | RecordIdentity, Field(discriminator="source")]


SimpleRecordValues = Annotated[
    ConstantValues | FieldValues | RecordIdentity | RelatedValues | IdentifierValues,
    Field(discriminator="source"),
]


class ScopeOption(RuleValue):
    """One way into an alternatives scope.

    ``all`` requires every key the option names, so a source with several
    values (a record related to three athletes) requires all three. ``any``
    accepts any one of the option's keys, and a source that names no key just
    contributes none instead of voiding the option.
    """

    all_of: Annotated[tuple[SimpleRecordValues, ...], Field(min_length=1, max_length=32)]
    match: Literal["all", "any"] = "all"


class AlternativeValues(RuleValue):
    source: Literal["alternatives"] = "alternatives"
    any_of: Annotated[tuple[ScopeOption, ...], Field(min_length=1, max_length=32)]


RecordValues = Annotated[
    ConstantValues
    | FieldValues
    | RecordIdentity
    | RelatedValues
    | IdentifierValues
    | AlternativeValues,
    Field(discriminator="source"),
]
PrincipalValues = Annotated[
    ConstantValues | ClaimValues | RelatedValues, Field(discriminator="source")
]


class FieldPredicate(RuleValue):
    path: PropertyPath
    operator: Literal["equals", "in", "not_in", "exists"]
    values: tuple[Scalar, ...] = ()

    @model_validator(mode="after")
    def validate_values(self):
        if self.operator == "exists" and self.values:
            raise ValueError("exists does not accept comparison values")
        if self.operator == "equals" and len(self.values) != 1:
            raise ValueError("equals requires exactly one comparison value")
        if self.operator in {"in", "not_in"} and not self.values:
            raise ValueError(f"{self.operator} requires comparison values")
        return self


class RecordSelector(RuleValue):
    asset_kinds: Annotated[frozenset[AssetKind], Field(min_length=1)]
    entity_types: frozenset[str] = frozenset()
    conditions: tuple[FieldPredicate, ...] = ()

    @model_validator(mode="after")
    def validate_entity_types(self):
        if self.entity_types and not self.asset_kinds <= {AssetKind.ENTITY, AssetKind.RELATIONSHIP}:
            raise ValueError("entity types require an entity or relationship selector")
        return self


class ClassificationScope(RuleValue):
    dimension_id: uuid.UUID
    values: RecordValues
    match: Literal["any", "all"] = "any"


class ClassificationRule(RuleValue):
    target: Literal["record", "table_rows"] = "record"
    table_id: uuid.UUID | None = None
    kind: Literal["classification"] = "classification"
    selector: RecordSelector
    scopes: tuple[ClassificationScope, ...] = ()
    markings: frozenset[uuid.UUID] = frozenset()
    properties: frozenset[str] = frozenset()
    operations: Annotated[frozenset[AccessOperation], Field(min_length=1)] = ALL_OPERATIONS

    @model_validator(mode="after")
    def validate_effect(self):
        if self.target == "table_rows":
            if (
                self.table_id is None
                or self.selector.asset_kinds != {AssetKind.DATATABLE}
                or self.properties
            ):
                raise ValueError(
                    "Table row rules require one exact table and cannot restrict columns"
                )
            for scope in self.scopes:
                expressions = (
                    [item for alternative in scope.values.any_of for item in alternative.all_of]
                    if isinstance(scope.values, AlternativeValues)
                    else [scope.values]
                )
                if any(
                    not isinstance(expression, (ConstantValues, FieldValues))
                    for expression in expressions
                ):
                    raise ValueError("Table row rules use fixed values or row columns")
        elif self.table_id is not None:
            raise ValueError("Only table row rules identify a table")
        if not self.scopes and not self.markings:
            raise ValueError("classification must assign a scope or marking")
        if self.properties and not self.selector.asset_kinds <= {
            AssetKind.ENTITY,
            AssetKind.RELATIONSHIP,
            AssetKind.DATATABLE,
        }:
            raise ValueError("field restrictions require entities, relationships, or data tables")
        if any(not name or name.startswith("__lodge_") for name in self.properties):
            raise ValueError("property names cannot be empty or reserved")
        return self


class PrincipalSelector(RuleValue):
    source: Literal["direct", "role", "group", "claim", "linked_entity", "capability"]
    principal_kind: Literal["user", "service_account", "public_app", "guest"] | None = None
    principal_id: str | None = None
    selector_id: uuid.UUID | None = None
    claim_condition: FieldPredicate | None = None
    role_scope: Literal["effective", "project"] = "effective"
    required_capability: Capability | None = None

    @model_validator(mode="after")
    def validate_selector(self):
        if self.source == "direct":
            if not self.principal_kind or not self.principal_id or not self.principal_id.strip():
                raise ValueError("direct grants require a principal kind and identifier")
        elif self.principal_kind is not None or self.principal_id is not None:
            raise ValueError("only direct grants identify an individual principal")
        if (self.source in {"role", "group"}) != (self.selector_id is not None):
            raise ValueError("role and group grants require exactly one selector identifier")
        if self.source != "claim" and self.claim_condition is not None:
            raise ValueError("claim predicates require a claim selector")
        if self.role_scope != "effective" and self.source != "role":
            raise ValueError("project role scope requires a role selector")
        if self.source == "capability" and self.required_capability is None:
            raise ValueError("capability grants require a current project capability")
        if (
            self.required_capability is not None
            and self.required_capability not in PROJECT_CAPABILITIES
        ):
            raise ValueError("grant conditions require a project capability")
        return self


class GrantScope(RuleValue):
    dimension_id: uuid.UUID
    whole_dimension: bool = False
    values: PrincipalValues | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.whole_dimension == (self.values is not None):
            raise ValueError("a grant selects a whole dimension or key values")
        return self


class GrantRule(RuleValue):
    kind: Literal["grant"] = "grant"
    selector: PrincipalSelector
    scopes: tuple[GrantScope, ...] = ()
    clearances: frozenset[uuid.UUID] = frozenset()

    @model_validator(mode="after")
    def validate_effect(self):
        if not self.scopes and not self.clearances:
            raise ValueError("a grant must assign keys, dimensions, or clearances")
        if (
            self.selector.source == "claim"
            and self.selector.claim_condition is None
            and (self.clearances or any(scope.whole_dimension for scope in self.scopes))
        ):
            raise ValueError("claim clearance grants require an explicit claim condition")
        for scope in self.scopes:
            if isinstance(scope.values, ClaimValues) and self.selector.source != "claim":
                raise ValueError("claim values require a verified claim selector")
            if isinstance(scope.values, RelatedValues) and self.selector.source != "linked_entity":
                raise ValueError("relationship values require a linked entity selector")
        return self


AccessRule = Annotated[ClassificationRule | GrantRule, Field(discriminator="kind")]
