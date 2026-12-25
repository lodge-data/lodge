"""Validated, fixed-cohort definitions for approved benchmark releases."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from croniter import croniter  # type: ignore[import-untyped]
from pydantic import Field, model_validator

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rules import FieldPredicate, RuleValue, Scalar
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

Name = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")]


class AggregateSource(RuleValue):
    kind: Literal[AssetKind.DATATABLE, AssetKind.ENTITY, AssetKind.RELATIONSHIP]
    id: uuid.UUID
    properties: Annotated[tuple[Name, ...], Field(min_length=1)]


class AggregateMetric(RuleValue):
    operation: Literal["avg", "sum", "count", "min", "max"]
    property: Name | None = None

    @model_validator(mode="after")
    def required_property(self):
        if self.operation != "count" and self.property is None:
            raise ValueError("This metric requires a property")
        return self


class ProtectedUnit(RuleValue):
    property: Name
    namespace: Literal["project"] = "project"


class FixedCohort(RuleValue):
    unit_ids: Annotated[tuple[Scalar, ...], Field(min_length=1, max_length=100_000)]
    conditions: tuple[FieldPredicate, ...] = ()


class AggregatePrivacy(RuleValue):
    min_distinct_units: int = Field(default=10, ge=2)
    max_contributions_per_unit: int = Field(default=1, ge=1)
    value_bounds: tuple[float, float] | None = None
    max_dominance: float = Field(default=0.2, gt=0, le=1)
    complementary_suppression: Literal[True] = True
    disclosurepolicy: uuid.UUID
    min_changed_units: int = Field(default=10, ge=2)
    require_disjoint_cells: Literal[True] = True

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.value_bounds is not None and self.value_bounds[0] >= self.value_bounds[1]:
            raise ValueError("The lower value bound must be below the upper bound")
        return self


class AudienceScope(RuleValue):
    dimension_id: uuid.UUID
    acceptable_keys: frozenset[uuid.UUID]


class AggregateAudience(RuleValue):
    scopes: tuple[AudienceScope, ...] = ()
    markings: frozenset[uuid.UUID] = frozenset()

    def requirements(self) -> AccessRequirements:
        return AccessRequirements(
            frozenset(ScopeRequirement(s.dimension_id, s.acceptable_keys) for s in self.scopes),
            self.markings,
        )


class AggregateReleaseDefinition(RuleValue):
    sources: Annotated[tuple[AggregateSource, ...], Field(min_length=1, max_length=100)]
    metric: AggregateMetric
    protectedunit: ProtectedUnit
    cohort: FixedCohort
    group_by: tuple[Name, ...] = ()
    allowedfilters: tuple[Name, ...] = ()
    resultaudience: AggregateAudience
    refreshschedule: str | None = None
    privacy: AggregatePrivacy

    @model_validator(mode="after")
    def supported_disclosure_contract(self):
        if self.allowedfilters:
            raise ValueError("Shared benchmarks use their approved fixed cohort and grouping")
        if self.metric.operation != "count" and self.privacy.value_bounds is None:
            raise ValueError("Numeric benchmarks require approved lower and upper value bounds")
        required = {self.protectedunit.property, *self.group_by}
        if self.metric.property is not None:
            required.add(self.metric.property)
        required.update(condition.path[0] for condition in self.cohort.conditions)
        if any(not required <= set(source.properties) for source in self.sources):
            raise ValueError(
                "Every source must explicitly include the unit, metric, grouping, and "
                "filter properties"
            )
        if self.refreshschedule is not None and not croniter.is_valid(self.refreshschedule):
            raise ValueError("The refresh schedule is not a valid cron expression")
        if len({(source.kind, source.id) for source in self.sources}) != len(self.sources):
            raise ValueError("A benchmark cannot include a source twice")
        return self
