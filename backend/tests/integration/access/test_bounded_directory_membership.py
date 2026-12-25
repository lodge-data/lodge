"""Bounded directories retain revision visibility when the fast path changes."""

import pytest
from sqlalchemy import text

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("store_state", ["present", "missing", "pruned_before_page"])
def test_bounded_directory_rechecks_membership_certificate(
    db_session, project, monkeypatch, store_state
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    for retired_entity in retired:
        retired_entity.archived_at = None
        db_session.add(retired_entity)
    db_session.commit()

    def prune():
        db_session.execute(
            text("DELETE FROM entity_graph_effective_membership_completions WHERE revision_id=:id"),
            {"id": revision.id},
        )
        db_session.execute(
            text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        )

    if store_state == "missing":
        prune()
    visibility = visibility_module.entity_visibility(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id for entity in [*winners, *retired]],
        bounded_directory=True,
    )
    if store_state == "missing":
        assert "LEFT JOIN effective_revision_memberships membership" in visibility.from_clause
    else:
        assert "AND NOT CASE WHEN EXISTS" in visibility.where_clause
    if store_state == "pruned_before_page":
        prune()

    page = visibility.page(order=parse_entity_order("name", definitions_by_name={}), limit=100)
    assert {row.entity_id for row in page} == {entity.id for entity in winners}


def test_bounded_directory_keeps_restricted_records_hidden(
    db_session, project, member, monkeypatch
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    winner_ids = [entity.id for entity in winners]
    candidate_ids = [*winner_ids, *(entity.id for entity in retired)]
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="gender", value_type="string"
        )
    )
    for entity in [*winners, *retired]:
        entity.archived_at = None
        entity.properties = {**entity.properties, "gender": "FEMALE"}
        db_session.add(entity)
        sync_entity_property_values(db_session, entity)
    db_session.flush()
    keys = define_dimension(db_session, project, "directory-membership", ["staff"])
    restrict_entity(db_session, keys, winner_ids[0], "staff")
    restrict_operation(
        db_session, keys, "entity", winner_ids[1], "embed", "staff", property_name="gender"
    )
    db_session.commit()

    def filtered():
        visibility = visibility_module.entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=candidate_ids,
            property_filters=[PropertyFilter("gender", "eq", ["FEMALE"])],
            correlated_property_filters=True,
            bounded_directory=True,
        )
        assert "AND NOT CASE WHEN EXISTS" in visibility.where_clause
        return {
            row.entity_id
            for row in visibility.page(
                order=parse_entity_order("name", definitions_by_name={}), limit=100
            )
        }

    with _as(project, member) as principal, public_disclosure():
        assert filtered() == {winner_ids[2]}
        grant_principal(db_session, keys, principal, "staff")
        assert filtered() == set(winner_ids)
