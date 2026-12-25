"""Duplicate identifier gates for ontology E2E audits."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit


def test_e2e_path_audit_fails_actionable_duplicate_hard_identifiers(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    namespace = _identity_namespace(db_session, project.tenant_id, name="orcid")
    _contract(
        db_session,
        project,
        entity_type="author",
        hard_identifier_namespaces=["orcid"],
    )
    first = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    second = _entity(db_session, project, entity_type="author", name="A. Lovelace")
    _identifier_claim(db_session, project, namespace, entity=first, entity_type="author")
    _identifier_claim(db_session, project, namespace, entity=second, entity_type="author")
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "fail"
    assert payload["resolution"]["duplicate_blocks_by_resolution_risk"] == [
        {
            "resolution_risk": "entity_unique_duplicate_block",
            "duplicate_blocks": 1,
            "duplicate_entities": 2,
        }
    ]
    assert set(payload["resolution"]["stage_timings_sec"]) >= {
        "active_revision",
        "contracts_by_strategy",
        "latest_runs_by_type",
        "active_contract_lookup",
        "duplicate_identifier_blocks",
        "duplicate_identifier_blocks.raw_identifier_blocks",
        "duplicate_identifier_blocks.active_entity_counts_by_type",
        "duplicate_identifier_blocks.composite_key_stats",
        "duplicate_identifier_blocks.cannot_link_counts",
        "duplicate_identifier_blocks.protected_cannot_link_counts",
        "duplicate_identifier_blocks.cannot_link_conflict_samples",
        "duplicate_identifier_blocks.risk_annotation",
        "invalid_contracts",
        "duplicate_blocks_by_resolution_risk",
        "duplicate_blocks_by_actionability",
        "actionable_duplicate_identifier_blocks",
    }
    assert all(value >= 0 for value in payload["resolution"]["stage_timings_sec"].values())
    assert any(
        item["code"] == "actionable_duplicate_identifier_blocks" for item in payload["findings"]
    )


def test_e2e_path_audit_honors_persisted_cannot_link_blocks_after_noop_run(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    namespace = _identity_namespace(db_session, project.tenant_id, name="openalex_author_id")
    conflict_namespace = _identity_namespace(db_session, project.tenant_id, name="orcid")
    contract = _contract(
        db_session,
        project,
        entity_type="author",
        hard_identifier_namespaces=["openalex_author_id", "orcid"],
    )
    first = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    second = _entity(db_session, project, entity_type="author", name="A. Lovelace")
    first_openalex_claim = _identifier_claim(
        db_session,
        project,
        namespace,
        entity=first,
        entity_type="author",
        value="A1",
        source_asset_kind="datatable",
        source_asset_id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        source_locator={"row_key": "row-a", "cell": {"column": "author_id"}},
        metadata_json={"source": "test.openalex"},
    )
    second_openalex_claim = _identifier_claim(
        db_session,
        project,
        namespace,
        entity=second,
        entity_type="author",
        value="A1",
        source_asset_kind="document",
        source_asset_id=uuid.UUID("00000000-0000-4000-8000-000000000002"),
        source_locator={"chunk_id": "chunk-a"},
        metadata_json={"source": "test.document_context"},
    )
    first_orcid_claim = _identifier_claim(
        db_session,
        project,
        conflict_namespace,
        entity=first,
        entity_type="author",
        value="0000-0001-0000-0001",
        source_asset_kind="datatable",
        source_asset_id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        source_locator={"row_key": "row-a", "cell": {"column": "orcid"}},
        metadata_json={"source": "test.openalex"},
    )
    second_orcid_claim = _identifier_claim(
        db_session,
        project,
        conflict_namespace,
        entity=second,
        entity_type="author",
        value="0000-0002-0000-0002",
        source_asset_kind="document",
        source_asset_id=uuid.UUID("00000000-0000-4000-8000-000000000002"),
        source_locator={"chunk_id": "chunk-b"},
        metadata_json={"source": "test.document_context"},
    )
    _cannot_link_decision(
        db_session,
        project,
        entity_type="author",
        namespace="openalex_author_id",
        value="A1",
        first=first,
        second=second,
    )
    _noop_resolution_run(db_session, project, entity_type="author", contract=contract)
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["resolution"]["duplicate_blocks_by_resolution_risk"] == [
        {
            "resolution_risk": "cannot_link_conflict_block",
            "duplicate_blocks": 1,
            "duplicate_entities": 2,
        }
    ]
    assert not any(
        item["code"] == "cannot_link_duplicate_identifier_blocks" for item in payload["findings"]
    )
    assert payload["resolution"]["source_data_conflicts"]["cannot_link_conflict_blocks"] == 1
    assert payload["resolution"]["source_data_conflicts"]["cannot_link_conflict_entities"] == 2
    assert payload["resolution"]["source_data_conflicts"]["cannot_link_conflict_pairs"] == 1
    block = payload["resolution"]["duplicate_identifier_blocks_top"][0]
    assert payload["resolution"]["source_data_conflicts"]["top"] == [block]
    assert block["latest_cannot_link_candidates"] == 0
    assert block["protected_cannot_link_decisions"] == 1
    assert block["cannot_link_pairs"] == 1
    assert len(block["cannot_link_conflict_samples"]) == 1
    sample = block["cannot_link_conflict_samples"][0]
    assert sample["namespace"] == "openalex_author_id"
    assert sample["entity_type"] == "author"
    assert sample["normalized_value"] == "A1"
    assert sample["entity_count"] == 2
    assert sample["pair_count"] == 1
    assert sample["covered_pair_count"] == 1
    assert sample["claim_sample_limit"] == 3
    assert sorted(sample["entities"], key=lambda item: item["entity_id"]) == sorted(
        [
            {"entity_id": str(second.id), "canonical_name": "A. Lovelace"},
            {"entity_id": str(first.id), "canonical_name": "Ada Lovelace"},
        ],
        key=lambda item: item["entity_id"],
    )
    assert len(sample["duplicate_identifier_claims"]) == 2
    assert {item["source_asset_kind"] for item in sample["duplicate_identifier_claims"]} == {
        "datatable",
        "document",
    }
    assert {
        item["source_locator"].get("row_key")
        for item in sample["duplicate_identifier_claims"]
        if item["source_locator"] and "row_key" in item["source_locator"]
    } == {"row-a"}
    assert sample["conflicting_identifier_namespaces"] == [
        {
            "namespace": "orcid",
            "values": [
                {
                    "normalized_value": "0000-0001-0000-0001",
                    "entity_count": 1,
                    "claim_count": 1,
                    "entity_ids": [str(first.id)],
                    "source_asset_kinds": ["datatable"],
                    "claim_samples": [
                        {
                            "claim_id": str(first_orcid_claim.id),
                            "entity_id": str(first.id),
                            "canonical_name": "Ada Lovelace",
                            "source_asset_kind": "datatable",
                            "source_asset_id": ("00000000-0000-4000-8000-000000000001"),
                            "source_locator": {
                                "row_key": "row-a",
                                "cell": {"column": "orcid"},
                            },
                            "confidence": 1.0,
                            "validation_status": "valid",
                            "metadata": {"source": "test.openalex"},
                        }
                    ],
                },
                {
                    "normalized_value": "0000-0002-0000-0002",
                    "entity_count": 1,
                    "claim_count": 1,
                    "entity_ids": [str(second.id)],
                    "source_asset_kinds": ["document"],
                    "claim_samples": [
                        {
                            "claim_id": str(second_orcid_claim.id),
                            "entity_id": str(second.id),
                            "canonical_name": "A. Lovelace",
                            "source_asset_kind": "document",
                            "source_asset_id": ("00000000-0000-4000-8000-000000000002"),
                            "source_locator": {"chunk_id": "chunk-b"},
                            "confidence": 1.0,
                            "validation_status": "valid",
                            "metadata": {"source": "test.document_context"},
                        }
                    ],
                },
            ],
        }
    ]
    assert [item["action"] for item in sample["claim_review_actions"]] == [
        "review_duplicate_identifier_claims",
        "review_conflicting_identifier_claims",
        "review_conflicting_identifier_claims",
    ]
    assert {item["namespace"] for item in sample["claim_review_actions"]} == {
        "openalex_author_id",
        "orcid",
    }
    assert sample["claim_review_actions"][0]["entity_count"] == 2
    assert sample["claim_review_actions"][0]["claim_count"] == 2
    assert {
        claim["claim_id"]
        for action in sample["claim_review_actions"]
        for claim in action["claim_samples"]
    } == {
        str(first_openalex_claim.id),
        str(second_openalex_claim.id),
        str(first_orcid_claim.id),
        str(second_orcid_claim.id),
    }
    assert len(sample["protected_decisions"]) == 1
    decision = sample["protected_decisions"][0]
    assert decision["decision_id"]
    assert {
        decision["source_entity_id"],
        decision["candidate_entity_id"],
    } == {str(first.id), str(second.id)}
    assert decision["source_kind"] == "hard_identifier_conflict_block"
    assert decision["evidence_label"] == "openalex_author_id"
    assert decision["evidence_value"] == "A1"
    assert decision["protected"] is True
    assert decision["decision_note"] == "conflicting hard identifier claims prevent merge"
    assert not any(
        item["code"] == "actionable_duplicate_identifier_blocks" for item in payload["findings"]
    )
    compact_claim_keys = (
        "claim_id",
        "entity_id",
        "canonical_name",
        "source_asset_kind",
        "source_asset_id",
        "source_locator",
        "validation_status",
    )
    compact_conflicting_namespaces = [
        {
            "namespace": namespace["namespace"],
            "value_count": len(namespace["values"]),
            "values": [
                {
                    "normalized_value": value["normalized_value"],
                    "entity_count": value["entity_count"],
                    "claim_count": value["claim_count"],
                    "source_asset_kinds": value["source_asset_kinds"],
                    "claim_samples": [
                        {key: claim[key] for key in compact_claim_keys}
                        for claim in value["claim_samples"]
                    ],
                }
                for value in namespace["values"]
            ],
        }
        for namespace in sample["conflicting_identifier_namespaces"]
    ]
    compact_review_actions = [
        {
            "action": action["action"],
            "reason": action["reason"],
            "namespace": action["namespace"],
            "normalized_value": action["normalized_value"],
            "entity_count": action.get("entity_count", 0),
            "claim_count": action.get("claim_count", 0),
            "claim_samples": [
                {key: claim[key] for key in compact_claim_keys} for claim in action["claim_samples"]
            ],
        }
        for action in sample["claim_review_actions"]
    ]
    conflict_findings = [
        item
        for item in payload["findings"]
        if item["code"] == "protected_source_data_identifier_conflicts"
    ]
    assert conflict_findings == [
        {
            "severity": "info",
            "code": "protected_source_data_identifier_conflicts",
            "message": (
                "Trusted source claims disagree, and the affected identifier "
                "duplicate blocks are protected by cannot-link decisions."
            ),
            "cannot_link_conflict_blocks": 1,
            "cannot_link_conflict_entities": 2,
            "cannot_link_conflict_pairs": 1,
            "claim_review_actions": 3,
            "samples": [
                {
                    "entity_type": "author",
                    "namespace": "openalex_author_id",
                    "normalized_value": "A1",
                    "duplicate_blocks": 1,
                    "duplicate_entities": 2,
                    "cannot_link_pairs": 1,
                    "protected_cannot_link_decisions": 1,
                    "conflict_sample_count": 1,
                    "claim_review_actions": compact_review_actions,
                    "protected_decision_samples": [
                        {
                            "decision_id": decision["decision_id"],
                            "source_entity_id": decision["source_entity_id"],
                            "candidate_entity_id": decision["candidate_entity_id"],
                            "source_kind": "hard_identifier_conflict_block",
                            "evidence_label": "openalex_author_id",
                            "evidence_value": "A1",
                        }
                    ],
                    "conflicting_identifier_namespaces": compact_conflicting_namespaces,
                }
            ],
        }
    ]
    assert payload["resolution"]["source_data_conflicts"]["top"][0][
        "cannot_link_conflict_samples"
    ] == [sample]


def _active_revision(
    session: Session,
    project: Project,
    *,
    membership_count: int,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status="active",
        metadata_json={"membership_count": membership_count},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(revision)
    session.add(project)
    session.flush()
    return revision


def _identity_namespace(session: Session, tenant_id: uuid.UUID, *, name: str) -> IdentityNamespace:
    namespace = session.exec(
        select(IdentityNamespace)
        .where(col(IdentityNamespace.tenant_id) == tenant_id)
        .where(col(IdentityNamespace.name) == name)
    ).one_or_none()
    if namespace is None:
        namespace = IdentityNamespace(tenant_id=tenant_id, name=name, display_name=name.upper())
        session.add(namespace)
        session.flush()
    return namespace


def _contract(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    hard_identifier_namespaces: list[str],
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name=entity_type,
        strategy="deterministic_only",
        hard_identifier_namespaces=hard_identifier_namespaces,
    )
    session.add(contract)
    session.flush()
    return contract


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _identifier_claim(
    session: Session,
    project: Project,
    namespace: IdentityNamespace,
    *,
    entity: Entity,
    entity_type: str,
    value: str = "0000-0001-0000-0001",
    source_asset_kind: str | None = None,
    source_asset_id: uuid.UUID | None = None,
    source_locator: dict | None = None,
    metadata_json: dict | None = None,
) -> EntityIdentifierClaim:
    claim = EntityIdentifierClaim(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=entity.id,
        entity_type_name=entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value=value,
        normalized_value=value,
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        source_locator=source_locator,
        validation_status="valid",
        metadata_json=metadata_json or {},
    )
    session.add(claim)
    session.flush()
    return claim


def _cannot_link_decision(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    namespace: str,
    value: str,
    first: Entity,
    second: Entity,
) -> EntityResolutionDecision:
    first_id, second_id = sorted([str(first.id), str(second.id)])
    decision = EntityResolutionDecision(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name=entity_type,
        pair_key=f"{first_id}:{second_id}",
        source_entity_id=uuid.UUID(first_id),
        candidate_entity_id=uuid.UUID(second_id),
        source_kind="hard_identifier_conflict_block",
        evidence_label=namespace,
        evidence_value=value,
        status="rejected",
        protected=True,
        decision_note="conflicting hard identifier claims prevent merge",
    )
    session.add(decision)
    session.flush()
    return decision


def _noop_resolution_run(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    contract: EntityResolutionContract,
) -> EntityResolutionRun:
    run = EntityResolutionRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=entity_type,
        status="completed",
        engine="sql_deterministic",
        counts={"cannot_link": 0, "auto_merge": 0, "review": 0},
        metadata_json={"candidate_summary": {}},
    )
    session.add(run)
    session.flush()
    return run
