from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.auditing.missing_claim_metrics import (
    missing_entity_unique_claim_breakdown,
)
from backend.modules.ontology.identity_resolution.auditing.missing_claim_samples import (
    missing_entity_unique_claim_samples,
)


def test_accuracy_audit_samples_entities_missing_unique_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["openalex_author_id"]
    claimed = _author(project, "Claimed Author")
    missing = _author(project, "Missing Author", source_asset_kind="document")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": namespace.name, "role": "entity_unique"}]
        },
    )
    db_session.add_all([claimed, missing, contract])
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=claimed.id,
            entity_type_name="author",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="https://openalex.org/A123",
            normalized_value="A123",
            validation_status=IDENTIFIER_CLAIM_VALID,
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
        sample_size=1,
    )

    samples = payload["entity_types"][0]["missing_entity_unique_claim_samples"]
    assert [sample["canonical_name"] for sample in samples] == ["Missing Author"]
    finding = next(
        item
        for item in payload["findings"]
        if item["code"] == "identity_entity_unique_claim_gap"
    )
    assert finding["samples"] == samples


def test_missing_claim_audits_use_set_based_claim_stages() -> None:
    breakdown_sql = _function_string_constants(missing_entity_unique_claim_breakdown)
    samples_sql = _function_string_constants(missing_entity_unique_claim_samples)

    assert "active_claim_entities AS MATERIALIZED" in breakdown_sql
    assert "active_claim_entities AS MATERIALIZED" in samples_sql
    assert "document_duplicate_names AS MATERIALIZED" in samples_sql
    assert "LEFT JOIN active_claim_entities" in breakdown_sql
    assert "LEFT JOIN active_claim_entities" in samples_sql
    assert "NOT EXISTS" not in breakdown_sql
    assert "NOT EXISTS" not in samples_sql
    assert "count(*) OVER" not in samples_sql


def _function_string_constants(function: object) -> str:
    code = getattr(function, "__code__")
    return "\n".join(str(item) for item in code.co_consts if isinstance(item, str))


def _author(
    project: Project,
    name: str,
    *,
    source_asset_kind: str | None = None,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=source_asset_kind,
    )
