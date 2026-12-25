"""Every path that supersedes a resolution contract must carry the same fields.

"Disable the active version, mint version+1 carrying everything forward" was
implemented three times: the service create, the name-rule store, and the admin
PATCH route, each with its own hand-listed column set. That is why a strategy
edit once reset eight policy fields to their defaults, and why name-rule
carry-forward had to be patched into all three separately.

The paths now share ``supersede_contract``, which copies the superseded version
by reflection over the mapper. These tests pin that by reflection too: the
distinctive-value map below must cover every policy column on the model, so a
column added later fails here until it is given a value, and each path is then
required to carry every column it does not itself set. A path that hand-lists a
default for a new column fails instead of silently resetting it.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import class_mapper
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.contracts_defaults import (
    ensure_resolution_contract,
)
from backend.modules.ontology.identity_resolution.name_rules import apply_name_rules

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

ENTITY_TYPE = "organization"

#: Columns a successor never inherits: its own identity, its own timestamps, its
#: branch namespace, the version/enabled pair and the recorded Main ancestor the
#: supersede mints, and the authorship stamps every path sets from its own actor.
NON_POLICY_COLUMNS = frozenset(
    {
        "id",
        "project_branch_id",
        "created_at",
        "updated_at",
        "version",
        "enabled",
        "main_base_version",
        "tenant_id",
        "project_id",
        "entity_type_name",
        "created_by",
        "updated_by",
    }
)

POLICY_COLUMNS = frozenset(
    column.key
    for column in class_mapper(EntityResolutionContract).columns
    if column.key not in NON_POLICY_COLUMNS
)

#: A recognisable value per policy column, so a reset to the model default is
#: visible rather than coincidentally equal.
DISTINCTIVE_POLICY: dict[str, Any] = {
    "strategy": "deterministic_only",
    "hard_identifier_namespaces": ["orcid"],
    "weak_identifier_namespaces": [],
    "identifier_role_config": {},
    "composite_key_config": {},
    "splink_blocking_config": {},
    "splink_comparison_config": {"marker": "comparison"},
    "cannot_link_rules": [
        {"kind": "conflicting_property", "path": "address", "normalization": "address"}
    ],
    "name_rules": [
        {
            "normalized_name": "cia",
            "display_name": "CIA",
            "decision": "same_entity",
            "note": "one agency in this corpus",
            "approved_by": None,
            "approved_via": "human",
            "aliases": ["central intelligence agency"],
        }
    ],
    "survivorship_policy": {"marker": "survivorship"},
    "candidate_storage_policy": {"mode": "aggregate_first", "store_review_samples": True},
    "qa_sample_size": 42,
    "auto_apply_confidence": 0.75,
    "review_mode": "llm",
    "activation_gate_config": {
        "enabled": True,
        "source_definition_required": False,
        "fail_on_candidate_truncation": True,
    },
    "cluster_validation_policy": {"enabled": True},
    "metadata_json": {"resolution_profile": "structured_deterministic", "marker": "metadata"},
}

#: Columns each path states for itself, and therefore is allowed to replace. A
#: column outside these sets must be carried by all three.
SPECIFIED_BY_APPLY_NAME_RULES = frozenset({"name_rules"})
#: ``create_resolution_contract`` states only what the caller states. The call
#: below names a strategy, and has to name the identifier namespaces too because
#: a disabled contract may not declare any -- carrying the seeded ``orcid``
#: namespace into a disabled strategy is refused rather than silently dropped.
#: The activation gate is derived from the strategy on every authoring path, so
#: naming a strategy names it too.
SPECIFIED_BY_CREATE = frozenset(
    {"strategy", "hard_identifier_namespaces", "activation_gate_config"}
)
SPECIFIED_BY_PATCH = POLICY_COLUMNS - frozenset({"name_rules"})
#: The default-contract bootstrap states the shape a default contract has. It
#: knows nothing about the review knobs or the name-rule lane.
SPECIFIED_BY_ENSURE_DEFAULT = POLICY_COLUMNS - frozenset(
    {"name_rules", "auto_apply_confidence", "review_mode"}
)


def _seed(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        version=1,
        enabled=True,
        **DISTINCTIVE_POLICY,
    )
    session.add(contract)
    session.commit()
    session.refresh(contract)
    return contract


def _successor(session: Session, project: Project) -> EntityResolutionContract:
    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
    ).first()
    assert contract is not None
    return contract


def _assert_carried(successor: EntityResolutionContract, specified: frozenset[str]) -> None:
    carried = sorted(POLICY_COLUMNS - specified)
    assert carried, "every policy column is specified by this path; nothing is being proved"
    for column in carried:
        assert getattr(successor, column) == DISTINCTIVE_POLICY[column], (
            f"{column} was not carried forward by this supersede path"
        )


def test_the_distinctive_map_covers_every_policy_column() -> None:
    """A column added to the model has to be given a value here first.

    Without this the reflection tests below would silently stop covering the
    new column, which is exactly the failure they exist to prevent.
    """

    assert set(DISTINCTIVE_POLICY) == set(POLICY_COLUMNS)
    for specified in (
        SPECIFIED_BY_APPLY_NAME_RULES,
        SPECIFIED_BY_CREATE,
        SPECIFIED_BY_PATCH,
        SPECIFIED_BY_ENSURE_DEFAULT,
    ):
        assert specified <= POLICY_COLUMNS


def test_apply_name_rules_carries_every_unspecified_column(
    db_session: Session,
    project: Project,
) -> None:
    _seed(db_session, project)

    successor, _applied = apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        changes=[{"name": "KUBARK", "decision": "same_entity"}],
    )
    db_session.commit()

    assert successor.version == 2
    _assert_carried(successor, SPECIFIED_BY_APPLY_NAME_RULES)


def test_create_resolution_contract_carries_every_unspecified_column(
    db_session: Session,
    project: Project,
) -> None:
    _seed(db_session, project)

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
        hard_identifier_namespaces=[],
    )
    db_session.commit()

    successor = _successor(db_session, project)
    assert successor.version == 2
    assert successor.strategy == "disabled"
    _assert_carried(successor, SPECIFIED_BY_CREATE)


def test_patch_route_carries_every_unspecified_column(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    contract = _seed(db_session, project)

    response = admin_client.patch(
        f"/api/admin/entity-resolution-contracts/{contract.id}",
        json={"qa_sample_size": 7},
    )

    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    db_session.expire_all()
    successor = _successor(db_session, project)
    assert successor.qa_sample_size == 7
    _assert_carried(successor, SPECIFIED_BY_PATCH)


def test_patch_route_does_not_reset_policy_it_was_not_asked_about(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The concrete regression: a one-field edit resetting the rest.

    ``qa_sample_size`` is the only thing this request states, so every other
    knob an operator configured, and every rule a reviewer approved, has to
    come through unchanged.
    """

    contract = _seed(db_session, project)

    response = admin_client.patch(
        f"/api/admin/entity-resolution-contracts/{contract.id}",
        json={"qa_sample_size": 7},
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    successor = _successor(db_session, project)
    assert successor.review_mode == "llm"
    assert successor.auto_apply_confidence == pytest.approx(0.75)
    assert successor.cluster_validation_policy == {"enabled": True}
    assert successor.survivorship_policy == {"marker": "survivorship"}
    assert successor.splink_comparison_config == {"marker": "comparison"}
    assert successor.metadata_json["marker"] == "metadata"
    assert [rule["normalized_name"] for rule in successor.name_rules] == ["cia"]
    assert uuid.UUID(str(successor.id)) != contract.id


def test_default_contract_refresh_carries_every_unspecified_column(
    db_session: Session,
    project: Project,
) -> None:
    """``ensure_resolution_contract`` is on the hot path of every run.

    It refreshes a default contract whose namespaces or strategy have drifted,
    which says nothing about the review knobs and nothing at all about approved
    name rules -- so everything it does not state has to survive the refresh.
    """

    contract = _seed(db_session, project)
    contract.metadata_json = {**dict(contract.metadata_json or {}), "default_contract": True}
    db_session.add(contract)
    db_session.commit()

    refreshed = ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ENTITY_TYPE,
    )
    db_session.commit()

    assert refreshed.version == 2, "the refresh did not supersede anything"
    _assert_carried(refreshed, SPECIFIED_BY_ENSURE_DEFAULT)


def test_patch_route_refuses_a_linked_record_key_on_an_undefined_relationship(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    contract = _seed(db_session, project)

    response = admin_client.patch(
        f"/api/admin/entity-resolution-contracts/{contract.id}",
        json={
            "composite_key_config": {
                "keys": [
                    {
                        "name": "same_parent",
                        "scope": "project",
                        "components": [
                            {"kind": "related_entity", "relationship_type": "nobody_defined_this"}
                        ],
                    }
                ]
            }
        },
    )

    assert response.status_code == 422, response.text
    assert "nobody_defined_this" in response.json()["detail"]
