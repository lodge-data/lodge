"""A sheet refresh must not re-version an unchanged contract, nor kill a run.

A person contract gained a system-made version on every refresh. Every operator
save writes the two admin-default gates (``max_duplicate_block_size``,
``max_candidate_pairs_considered``) that a tabular mapping never states. The
source sync compared the whole gate dict, saw a mismatch, and minted a copy
without them. That copy disabled the version a resolution run was executing, and
the run's next pass died with "resolution contract is not active for this project"
after the first pass had already applied merges.

These tests pin both halves: the sync leaves an operator-tuned contract alone
when the source has not changed, and a run outlives a supersede that kept its
policy while still stopping on one that changed it.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.modules.ontology.identity_resolution.contracts_validation import (
    default_activation_gate_config_for_strategy,
)
from backend.modules.ontology.identity_resolution.runs.contract_preflight import (
    validated_resolution_contract,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_merge import (
    same_composite_keys,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

pytestmark = pytest.mark.unit

ENTITY_TYPE = "person"
OPERATOR_ONLY_GATES = {"max_duplicate_block_size", "max_candidate_pairs_considered"}


def _versions(session: Session, project: Project) -> list[EntityResolutionContract]:
    return list(
        session.exec(
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.project_id) == project.id)
            .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
            .order_by(col(EntityResolutionContract.version))
        )
    )


def _synced_contract(session: Session, project: Project, mapping) -> EntityResolutionContract:
    contract = ensure_source_defined_resolution_contract_for_mapping(
        session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert contract is not None
    session.commit()
    return contract


def _operator_save(
    session: Session,
    project: Project,
    current: EntityResolutionContract,
    **overrides,
) -> EntityResolutionContract:
    """What the admin PATCH writes: the stored gates run through the defaults."""

    row = supersede_contract(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        current=current,
        activation_gate_config=default_activation_gate_config_for_strategy(
            current.strategy, current.activation_gate_config
        ),
        **overrides,
    )
    session.commit()
    return row


def _person_mapping(session: Session, project: Project, **identity_resolution):
    _table, mapping = source_mapping(
        session,
        project,
        entity_type=ENTITY_TYPE,
        identity_columns=["athlete_key"],
        identity_resolution=identity_resolution or None,
    )
    return mapping


def _preflight(session: Session, project: Project, pinned: EntityResolutionContract):
    """What every fixpoint pass runs before it does any work."""

    return validated_resolution_contract(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=pinned.id,
        adjudicator_check=lambda _session: True,
        legacy_scorer_url=lambda: None,
    )


def test_a_refresh_after_an_operator_save_leaves_the_contract_alone(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _person_mapping(db_session, project)
    first = _synced_contract(db_session, project, mapping)
    assert not OPERATOR_ONLY_GATES & set(first.activation_gate_config)

    saved = _operator_save(db_session, project, first)
    assert OPERATOR_ONLY_GATES <= set(saved.activation_gate_config)

    for _refresh in range(3):
        refreshed = _synced_contract(db_session, project, mapping)
        assert refreshed.id == saved.id

    versions = _versions(db_session, project)
    assert [row.version for row in versions] == [first.version, saved.version]
    assert versions[-1].enabled is True


def _declared_key(path: str) -> dict:
    return {
        "name": "same_email",
        "role": "entity_unique",
        "scope": "project",
        "components": [{"kind": "property", "path": [path]}],
    }


def test_a_refresh_after_a_key_is_added_leaves_the_contract_alone(
    db_session: Session,
    project: Project,
) -> None:
    """An added key is stored last and a sync lists it first: that is not a change."""

    mapping = _person_mapping(db_session, project)
    first = _synced_contract(db_session, project, mapping)
    source_keys = list(first.composite_key_config["keys"])
    assert source_keys
    saved = _operator_save(
        db_session,
        project,
        first,
        composite_key_config={"keys": [*source_keys, _declared_key("email")]},
    )

    assert _synced_contract(db_session, project, mapping).id == saved.id
    assert [row.version for row in _versions(db_session, project)] == [
        first.version,
        saved.version,
    ]


def test_same_composite_keys_ignores_order_and_nothing_else() -> None:
    other = {**_declared_key("phone"), "name": "same_phone"}
    email = _declared_key("email")

    assert same_composite_keys({"keys": [email, other]}, {"keys": [other, email]})
    assert same_composite_keys(None, {})
    assert not same_composite_keys({"keys": [email, other]}, {"keys": [email]})
    assert not same_composite_keys({"keys": [email]}, {"keys": [_declared_key("phone")]})


def test_a_real_source_change_still_supersedes_and_keeps_operator_gates(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _person_mapping(db_session, project)
    first = _synced_contract(db_session, project, mapping)
    saved = _operator_save(db_session, project, first)

    mapping.mapping_config = {
        **dict(mapping.mapping_config or {}),
        "identity_resolution": {
            "composite_from_identity_columns": True,
            "activation_gates": {"max_hard_identifier_conflicts": 2},
        },
    }
    db_session.add(mapping)
    db_session.commit()
    resynced = _synced_contract(db_session, project, mapping)

    assert resynced.version > saved.version
    gates = resynced.activation_gate_config
    assert gates["max_hard_identifier_conflicts"] == 2
    for key in OPERATOR_ONLY_GATES:
        assert gates[key] == saved.activation_gate_config[key]


def test_a_gate_the_source_stops_stating_is_withdrawn(
    db_session: Session,
    project: Project,
) -> None:
    """Carrying unstated keys must not freeze a gate the source used to own."""

    mapping = _person_mapping(
        db_session,
        project,
        composite_from_identity_columns=True,
        activation_gates={"max_cannot_link": 4},
    )
    first = _synced_contract(db_session, project, mapping)
    assert first.activation_gate_config["max_cannot_link"] == 4

    mapping.mapping_config = {
        key: value
        for key, value in dict(mapping.mapping_config or {}).items()
        if key != "identity_resolution"
    }
    db_session.add(mapping)
    db_session.commit()
    resynced = _synced_contract(db_session, project, mapping)

    assert resynced.version > first.version
    assert "max_cannot_link" not in resynced.activation_gate_config


def test_a_run_pinned_to_a_superseded_version_continues_when_the_policy_is_unchanged(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _person_mapping(db_session, project)
    pinned = _synced_contract(db_session, project, mapping)

    # A supersede that restates the same policy: what a no-op operator save
    # or branch promotion mints.
    successor = supersede_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        current=pinned,
    )
    db_session.commit()
    db_session.refresh(pinned)
    assert pinned.enabled is False and successor.enabled is True

    contract, _engine = _preflight(db_session, project, pinned)

    assert contract.id == pinned.id


def test_a_run_pinned_to_a_superseded_version_stops_when_the_policy_changed(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _person_mapping(db_session, project)
    pinned = _synced_contract(db_session, project, mapping)
    _operator_save(db_session, project, pinned, qa_sample_size=pinned.qa_sample_size + 5)

    with pytest.raises(InvalidResolutionContractError, match="different policy"):
        _preflight(db_session, project, pinned)


def test_a_disabled_contract_with_no_version_in_force_is_still_rejected(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _person_mapping(db_session, project)
    pinned = _synced_contract(db_session, project, mapping)
    pinned.enabled = False
    db_session.add(pinned)
    db_session.commit()

    with pytest.raises(InvalidResolutionContractError, match="not active for this project"):
        _preflight(db_session, project, pinned)
