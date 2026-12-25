"""Resolution-contract setup for generated ontology stress fixtures."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contracts import validate_resolution_contract
from backend.modules.ontology.stress_fixture.asset_boundary import (
    STRESS_ASSET_PERSON,
    asset_boundary_fixture_enabled,
)
from backend.modules.ontology.stress_fixture.config import OntologyStressFixtureConfig
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
    ensure_probabilistic_contract,
    probabilistic_fixture_enabled,
)
from backend.modules.ontology.stress_fixture.sql import (
    DERIVED_MENTION,
    PROJECTOR_ID,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
)
from backend.modules.ontology.stress_fixture.tenant import _tenant_filter


def _ensure_resolution_contracts(
    session: Session,
    *,
    project: Project,
    config: OntologyStressFixtureConfig,
) -> dict[str, EntityResolutionContract]:
    # The fact-lift lane's own tables state one more record of the same author or
    # publication, and a materialization keeps this gate, so the gate allows it.
    lifted_records = 1 if config.semantic_fact_lift_rows > 0 else 0
    desired = {
        STRESS_AUTHOR: (
            RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ["orcid"],
            _stress_activation_gate_config(
                max_duplicate_block_size=config.author_duplicates + lifted_records
            ),
        ),
        STRESS_PUBLICATION: (
            RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ["doi", "pmid"],
            _stress_activation_gate_config(
                max_duplicate_block_size=config.publication_duplicates + lifted_records
            ),
        ),
        STRESS_INSTITUTION: (
            RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ["ror_id"],
            _stress_activation_gate_config(max_duplicate_block_size=config.institution_duplicates),
        ),
        STRESS_DOCUMENT_INSTITUTION: (
            RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ["ror_id"],
            _stress_activation_gate_config(max_duplicate_block_size=config.document_duplicates),
        ),
        DERIVED_MENTION: (RESOLUTION_STRATEGY_DISABLED, [], {}),
        STRESS_AUTHORSHIP_FACT: (RESOLUTION_STRATEGY_DISABLED, [], {}),
    }
    if asset_boundary_fixture_enabled(config):
        desired[STRESS_ASSET_PERSON] = (
            RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ["orcid"],
            _stress_activation_gate_config(
                max_duplicate_block_size=config.asset_boundary_person_duplicates
            ),
        )
    contracts = {
        entity_type: _ensure_contract(
            session,
            project=project,
            entity_type=entity_type,
            strategy=strategy,
            hard_namespaces=hard_namespaces,
            activation_gate_config=activation_gate_config,
        )
        for entity_type, (strategy, hard_namespaces, activation_gate_config) in desired.items()
    }
    probabilistic_contract = ensure_probabilistic_contract(
        session,
        project=project,
        enabled=probabilistic_fixture_enabled(config),
    )
    if probabilistic_contract is not None:
        contracts[STRESS_PROBABILISTIC_ORGANIZATION] = probabilistic_contract
    return contracts


def _ensure_contract(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    strategy: str,
    hard_namespaces: list[str],
    activation_gate_config: dict[str, Any],
) -> EntityResolutionContract:
    validate_resolution_contract(
        entity_type_name=entity_type,
        hard_identifier_namespaces=hard_namespaces,
        weak_identifier_namespaces=[],
        strategy=strategy,
        activation_gate_config=activation_gate_config,
    )
    existing = _active_contract(session, project=project, entity_type=entity_type)
    if (
        existing is not None
        and existing.strategy == strategy
        and list(existing.hard_identifier_namespaces or []) == hard_namespaces
        and not list(existing.weak_identifier_namespaces or [])
        and dict(existing.activation_gate_config or {}) == activation_gate_config
    ):
        return existing
    if existing is not None:
        existing.enabled = False
        session.add(existing)

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=_next_contract_version(session, project=project, entity_type=entity_type),
        enabled=True,
        strategy=strategy,
        hard_identifier_namespaces=hard_namespaces,
        weak_identifier_namespaces=[],
        cannot_link_rules=[{"kind": "conflicting_hard_identifier", "namespaces": hard_namespaces}],
        # Stress fixtures exercise scale mechanics (sharding, revisions,
        # projection) on synthetic identifier-driven data; the semantic
        # ANN lane is out of scope, so opt out explicitly rather than
        # trip the SQL-only blocking backstop.
        splink_blocking_config={"allow_sql_only_blocking": True},
        survivorship_policy={
            "keeper_order": ["mention_count_desc", "source_count_desc", "created_at_asc"],
        },
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["review"],
            "retain_actions": ["review"],
            "persist_review_samples": False,
        },
        qa_sample_size=0,
        activation_gate_config=activation_gate_config,
        metadata_json={
            "source_defined": True,
            "stress_fixture": True,
            "projector_id": PROJECTOR_ID,
            "merge_authority": "entity_resolution_contract_and_graph_revision_activation",
        },
    )
    session.add(contract)
    session.flush()
    return contract


def _stress_activation_gate_config(*, max_duplicate_block_size: int) -> dict[str, Any]:
    return {
        "enabled": True,
        "source_definition_required": True,
        "fail_on_candidate_truncation": True,
        "max_duplicate_block_size": max_duplicate_block_size,
        "max_oversized_blocks": 0,
    }


def _active_contract(
    session: Session,
    *,
    project: Project,
    entity_type: str,
) -> EntityResolutionContract | None:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
        .limit(1)
    )
    stmt = _tenant_filter(stmt, EntityResolutionContract, project.tenant_id)
    return session.exec(stmt).one_or_none()


def _next_contract_version(
    session: Session,
    *,
    project: Project,
    entity_type: str,
) -> int:
    value = session.exec(
        select(func.max(col(EntityResolutionContract.version)))
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
    ).one()
    return int(value or 0) + 1


__all__ = ["_ensure_resolution_contracts"]
