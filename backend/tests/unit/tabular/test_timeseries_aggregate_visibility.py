"""Cached time-series aggregates apply read and aggregate requirements per field."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.timeseries.visibility import visible_timeseries_property_names
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_operation
from backend.tests.unit.access.test_marking_write_protection import _entity

pytestmark = pytest.mark.unit


def test_aggregate_names_apply_read_and_operation_requirements_independently(
    db_session: Session, project: Project, member: User
) -> None:
    entity = _entity(db_session, project, salary=10, revenue=20, points=30)
    keys = define_dimension(db_session, project, "metrics", ["staff", "aggregate"])
    _protect_property(db_session, keys, entity, "salary", "staff")
    restrict_operation(
        db_session, keys, "entity", entity.id, "aggregate", "aggregate", property_name="revenue"
    )
    with _as(project, member) as principal:
        names = {"salary", "revenue", "points"}
        assert visible_timeseries_property_names(
            db_session, entities=[entity], property_names=names
        ) == {entity.id: {"points"}}
        assert visible_timeseries_property_names(
            db_session, entities=[entity], property_names=names, operation="read"
        ) == {entity.id: {"revenue", "points"}}
        grant_principal(db_session, keys, principal, "staff", "aggregate")
        assert visible_timeseries_property_names(
            db_session, entities=[entity], property_names=names
        ) == {entity.id: names}
