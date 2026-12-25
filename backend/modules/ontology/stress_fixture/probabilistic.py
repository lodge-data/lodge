"""Probabilistic identity-resolution lane for ontology stress fixtures."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contracts import validate_resolution_contract
from backend.modules.ontology.stress_fixture.sql import (
    PROJECTOR_ID,
    entity_contribution_insert_sql,
    entity_insert_sql,
    identifier_claim_insert_sql,
    pseudonym_name_sql,
)

STRESS_PROBABILISTIC_ORGANIZATION = "stress_probabilistic_organization"
_ORGANIZATION_PSEUDONYM_NAME_STEMS = (
    "Aurora Synthex Collective",
    "Beacon Verge Institute",
    "Cinder Holt Consortium",
    "Dune Ferris Alliance",
    "Echo Marlow Foundation",
)


def probabilistic_fixture_enabled(config: Any) -> bool:
    return int(getattr(config, "probabilistic_groups", 0) or 0) > 0


def probabilistic_expected_active_count(config: Any) -> int:
    groups = int(getattr(config, "probabilistic_groups", 0) or 0)
    duplicates = int(getattr(config, "probabilistic_duplicates", 1) or 1)
    review_groups = min(
        groups,
        int(getattr(config, "probabilistic_review_groups", 0) or 0),
    )
    pseudonym_groups = min(
        max(0, groups - review_groups),
        int(getattr(config, "probabilistic_pseudonym_groups", 0) or 0),
    )
    auto_groups = max(0, groups - review_groups - pseudonym_groups)
    return auto_groups + (review_groups + pseudonym_groups) * duplicates


def ensure_probabilistic_entity_type(session: Session, *, project: Project) -> None:
    stmt = (
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .where(col(EntityTypeDefinition.name) == STRESS_PROBABILISTIC_ORGANIZATION)
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
    )
    stmt = _tenant_filter(stmt, EntityTypeDefinition, project.tenant_id)
    if session.exec(stmt).one_or_none() is not None:
        return
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=STRESS_PROBABILISTIC_ORGANIZATION,
            display_name="Stress Probabilistic Organization",
            properties=[
                {"name": "wikidata_qid", "type": "string", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        )
    )
    session.flush()


def ensure_probabilistic_contract(
    session: Session,
    *,
    project: Project,
    enabled: bool,
) -> EntityResolutionContract | None:
    if not enabled:
        return None
    hard_namespaces: list[str] = []
    weak_namespaces = ["wikidata_qid"]
    activation_gate_config = {
        "enabled": True,
        "source_definition_required": True,
        "fail_on_candidate_truncation": True,
        "max_oversized_blocks": 0,
    }
    validate_resolution_contract(
        entity_type_name=STRESS_PROBABILISTIC_ORGANIZATION,
        hard_identifier_namespaces=hard_namespaces,
        weak_identifier_namespaces=weak_namespaces,
        strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        qa_sample_size=25,
        activation_gate_config=activation_gate_config,
    )
    existing = _active_contract(
        session,
        project=project,
        entity_type=STRESS_PROBABILISTIC_ORGANIZATION,
    )
    # Synthetic identifier-driven stress data; the semantic ANN lane is
    # out of scope, so opt out of it explicitly (see resolution_contracts.py).
    blocking_config = {
        "allow_sql_only_blocking": True,
        "max_block_size": 20,
        "max_candidate_pairs": 500_000,
    }
    if (
        existing is not None
        and existing.strategy == RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
        and list(existing.hard_identifier_namespaces or []) == hard_namespaces
        and list(existing.weak_identifier_namespaces or []) == weak_namespaces
        and dict(existing.activation_gate_config or {}) == activation_gate_config
        and dict(existing.splink_blocking_config or {}) == blocking_config
    ):
        return existing
    if existing is not None:
        existing.enabled = False
        session.add(existing)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_PROBABILISTIC_ORGANIZATION,
        version=_next_contract_version(
            session,
            project=project,
            entity_type=STRESS_PROBABILISTIC_ORGANIZATION,
        ),
        enabled=True,
        strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        hard_identifier_namespaces=hard_namespaces,
        weak_identifier_namespaces=weak_namespaces,
        cannot_link_rules=[],
        survivorship_policy={
            "keeper_order": ["mention_count_desc", "source_count_desc", "created_at_asc"],
        },
        splink_blocking_config=blocking_config,
        splink_comparison_config={"scoring": "calibrated_name"},
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": [
                RESOLUTION_CANDIDATE_AUTO_MERGE,
                RESOLUTION_CANDIDATE_REVIEW,
            ],
            "retain_actions": [RESOLUTION_CANDIDATE_REVIEW],
            "persist_review_samples": True,
        },
        qa_sample_size=25,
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


def probabilistic_fixture_sql_statement_steps() -> tuple[tuple[str, str], ...]:
    return (
        ("drop_probabilistic_stage_table", "DROP TABLE IF EXISTS stress_probabilistic_orgs"),
        ("stage_probabilistic_organizations", _stage_sql()),
        (
            "insert_probabilistic_organization_entities",
            entity_insert_sql(
                "stress_probabilistic_orgs",
                STRESS_PROBABILISTIC_ORGANIZATION,
            ),
        ),
        (
            "insert_probabilistic_organization_contributions",
            entity_contribution_insert_sql("stress_probabilistic_orgs"),
        ),
        (
            "insert_probabilistic_organization_weak_claims",
            identifier_claim_insert_sql(
                "stress_probabilistic_orgs",
                "wikidata_qid",
                "wikidata_namespace_id",
            ),
        ),
    )


def _stage_sql() -> str:
    pseudonym_name = pseudonym_name_sql(
        _ORGANIZATION_PSEUDONYM_NAME_STEMS, suffix_alphabet="klmnopqrst"
    )
    return f"""
    CREATE TEMP TABLE stress_probabilistic_orgs ON COMMIT DROP AS
    SELECT
      gen_random_uuid() AS entity_id,
      g AS group_index,
      v AS variant_index,
      CASE
        WHEN g <= :probabilistic_review_groups AND v = 1
          THEN 'Stress Probabilistic Research Center ' || lpad(g::text, 8, '0')
        WHEN g <= :probabilistic_review_groups
          THEN 'Stress Probabilistic Research Centre ' || lpad(g::text, 8, '0')
        WHEN g <= :probabilistic_review_groups + :probabilistic_pseudonym_groups
          THEN {pseudonym_name}
        ELSE 'Stress Probabilistic Organization ' || lpad(g::text, 8, '0')
      END AS name,
      'QSTRESS' || lpad(g::text, 8, '0') AS identifier,
      CASE WHEN v = 1 THEN 9 ELSE 2 END AS mention_count,
      jsonb_build_object(
        'wikidata_qid', 'QSTRESS' || lpad(g::text, 8, '0'),
        'batch_tag', :batch_tag,
        'group_index', g,
        'variant_index', v,
        'probabilistic_review_group', g <= :probabilistic_review_groups,
        'probabilistic_pseudonym_group',
        g > :probabilistic_review_groups
          AND g <= :probabilistic_review_groups + :probabilistic_pseudonym_groups
      ) AS properties,
      jsonb_build_object(
        'kind', 'probabilistic_organization',
        'group_index', g,
        'variant_index', v
      ) AS locator
    FROM generate_series(1, :probabilistic_groups) AS g
    CROSS JOIN generate_series(1, :probabilistic_duplicates) AS v
    """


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


def _tenant_filter(statement: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return statement.where(col(model.tenant_id).is_(None))
    return statement.where(col(model.tenant_id) == tenant_id)


__all__ = [
    "STRESS_PROBABILISTIC_ORGANIZATION",
    "ensure_probabilistic_contract",
    "ensure_probabilistic_entity_type",
    "probabilistic_expected_active_count",
    "probabilistic_fixture_enabled",
    "probabilistic_fixture_sql_statement_steps",
]
