"""Validation limits for time-series cohort requests."""

from typing import Sequence

MAX_COHORT_GROUP_FILTERS = 4
MAX_COHORT_GROUP_VALUES = 2_500


class InvalidCohortShape(ValueError):
    """A cohort's group filters can never be satisfied, however often it is retried."""


def validate_cohort_group_filters(
    group_filters: dict[str, list[str]], group_by: Sequence[str]
) -> None:
    """Reject group filters that are over the bounds or name a property not grouped by."""

    if len(group_filters) > MAX_COHORT_GROUP_FILTERS:
        raise InvalidCohortShape(
            f"A cohort accepts at most {MAX_COHORT_GROUP_FILTERS} group filters."
        )
    if not set(group_filters).issubset(group_by):
        raise InvalidCohortShape("Cohort group filters must also be summary group properties.")
    for values in group_filters.values():
        if not values or len(values) > MAX_COHORT_GROUP_VALUES:
            raise InvalidCohortShape(
                f"Each cohort group filter requires 1-{MAX_COHORT_GROUP_VALUES} values."
            )
