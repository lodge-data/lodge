"""An explicit entity cohort never checks operation requirements for its whole project."""

import uuid

import pytest
from sqlalchemy import text

from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.integration.tabular.test_read_cache_page import _seed
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scope", ["selected", "empty", "project"])
@pytest.mark.parametrize("membership_threshold", [1, 512])
def test_operation_probe_considers_only_the_explicit_cohort(
    db_session, project, monkeypatch, scope, membership_threshold
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", membership_threshold)
    people = _seed(db_session, project)
    all_ids = {person.id for person in people.values()}
    selected = [people["Ada"].id, uuid.uuid4()]
    requested = selected if scope == "selected" else [] if scope == "empty" else None
    expected = {people["Ada"].id} if scope == "selected" else set() if scope == "empty" else all_ids
    observed = []
    original = visibility_module.operation_admitted_sql

    def inspect_candidates(**kwargs):
        observed.append(kwargs["candidate_ids_sql"])
        return original(**kwargs)

    monkeypatch.setattr(visibility_module, "operation_admitted_sql", inspect_candidates)
    visibility = visibility_module.entity_visibility(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=requested,
        operation="export",
    )
    page = visibility.page(order=parse_entity_order("name", definitions_by_name={}), limit=10)

    assert len(observed) == 1
    candidates = db_session.execute(
        text(f"{visibility.with_clause} SELECT ARRAY({observed[0]})"), visibility.params
    ).scalar_one()
    assert set(candidates) == expected
    assert not page, "bounding the probe must retain export refusals for the fixture reader"


@pytest.mark.parametrize("bounded_directory", [True, False])
def test_bounded_property_filter_preserves_public_access_decisions(
    db_session, project, member, monkeypatch, bounded_directory
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    db_session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="position", value_type="string"
        )
    )
    db_session.flush()
    people = _seed(db_session, project)
    ids = {name: person.id for name, person in people.items()}
    keys = define_dimension(db_session, project, "public-property", ["staff"])
    restrict_entity(db_session, keys, ids["Bea"], "staff")
    restrict_operation(
        db_session, keys, "entity", ids["Ada"], "embed", "staff", property_name="position"
    )
    db_session.commit()

    def filtered():
        visibility = visibility_module.entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[*ids.values(), uuid.uuid4()],
            property_filters=[PropertyFilter("position", "eq", ["G"])],
            correlated_property_filters=True,
            bounded_directory=bounded_directory,
        )
        return {
            row.entity_id
            for row in visibility.page(
                order=parse_entity_order("name", definitions_by_name={}), limit=100
            )
        }

    with _as(project, member) as principal, public_disclosure():
        assert filtered() == set(ids.values()) - {ids["Ada"], ids["Bea"]}
        grant_principal(db_session, keys, principal, "staff")
        assert filtered() == set(ids.values())
