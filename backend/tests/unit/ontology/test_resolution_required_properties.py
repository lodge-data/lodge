"""Required identity facts constrain every proposed merge component."""

import pytest

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    hold_relationship_collapsing_auto_merges,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    validate_property_conflict_rules,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from tests.unit.branches.test_resolution_component_auto_merge_validation import _candidate

RULE = {
    "kind": "conflicting_property",
    "path": "category",
    "required": True,
    "value_aliases": {"alpha": "a", "beta": "b"},
}


@pytest.mark.parametrize(
    "right_value,action",
    [
        ("ALPHA", "auto_merge"),
        ("a", "auto_merge"),
        ("beta", "cannot_link"),
        (None, "review"),
        ("", "review"),
        ("unknown", "review"),
        (["a", "b"], "review"),
    ],
)
def test_required_property_is_enforced_at_acceptance(db_session, project, right_value, action):
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="organization",
            canonical_name="Example",
            properties={"category": value},
        )
        for value in ("alpha", right_value)
    ]
    contract = EntityResolutionContract(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name="organization",
        version=1,
        cannot_link_rules=[RULE],
    )
    db_session.add_all([*entities, contract])
    db_session.flush()
    run = EntityResolutionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="organization",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    candidate = _candidate(run=run, contract=contract, left=entities[0], right=entities[1], score=1)
    result = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=[candidate],
    )
    assert candidate.action == action
    assert result.held_for_review == int(action == "review")
    assert result.blocked_as_cannot_link == int(action == "cannot_link")


@pytest.mark.parametrize(
    "update",
    [
        {"required": "true"},
        {"value_aliases": []},
        {"value_aliases": {"": "a"}},
        {"value_aliases": {"A": "one", "a": "two"}},
        {"value_aliases": {"alpha": "a", "a": "b"}},
        {"value_aliases": {"_": "a"}},
    ],
)
def test_invalid_required_property_contracts_are_rejected(update):
    with pytest.raises(InvalidResolutionContractError):
        validate_property_conflict_rules([{**RULE, **update}])


def test_existing_merged_member_cannot_hide_an_unknown_required_fact(db_session, project):
    import backend.modules.ontology.identity_resolution as ir
    from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

    revision, keepers, members = _merge_pairs(db_session, project, pairs=1)
    keeper = keepers[0]
    keeper.properties = {**keeper.properties, "category": "a"}
    db_session.add(keeper)
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    other = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="gamma_person",
        canonical_name="Another source",
        properties={"category": "a"},
    )
    contract = EntityResolutionContract(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name="gamma_person",
        version=2,
        cannot_link_rules=[RULE],
    )
    db_session.add_all([other, contract])
    db_session.flush()
    run = EntityResolutionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        contract_id=contract.id,
        contract_version=2,
        entity_type_name="gamma_person",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    candidate = _candidate(run=run, contract=contract, left=keeper, right=other, score=1)
    result = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=[candidate],
    )
    assert candidate.action == "review"
    assert result.blocked_reasons == {"unverified_required_property": 1}
