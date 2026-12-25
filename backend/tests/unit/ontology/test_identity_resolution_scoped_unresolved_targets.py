from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.auditing.accuracy_audit import (
    collect_identity_resolution_accuracy_audit,
)


def test_audit_explains_source_scoped_unresolved_target_claim_gaps(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Authorships",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "work_id", "type": "TEXT"},
            {"name": "author_name", "type": "TEXT"},
            {"name": "author_position", "type": "TEXT"},
        ],
        row_count=2,
        source_filename="authorships.csv",
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Authorship mapping",
        schema_fingerprint="authorship-schema",
        mapping_config={
            "entity_type": "authorship",
            "identity_columns": ["work_id", "author_name", "author_position"],
            "relationship_mappings": [
                {
                    "relationship_type": "authorship_author",
                    "source_columns": ["author_id"],
                    "target_entity_type": "author",
                    "target_identity_columns": ["author_id"],
                    "unresolved_target_policy": {
                        "key": "source_authorship_missing_author_id",
                        "mode": "scoped_entity",
                        "entity_type": "author",
                        "name_column": "author_name",
                        "identity_columns": [
                            "work_id",
                            "author_name",
                            "author_position",
                        ],
                    },
                }
            ],
        },
    )
    db_session.add(mapping)
    db_session.flush()
    db_session.add_all(
        [
            _scoped_target_author(
                project,
                mapping_id=mapping.id,
                table_id=table.id,
                name="Ada Lovelace",
                source_identity_key="authorship:W1:Ada:first",
                identity={
                    "work_id": "W1",
                    "author_name": "Ada Lovelace",
                    "author_position": "first",
                },
            ),
            _scoped_target_author(
                project,
                mapping_id=mapping.id,
                table_id=table.id,
                name="Grace Hopper",
                source_identity_key=None,
                identity={
                    "work_id": "W2",
                    "author_name": "Grace Hopper",
                    "author_position": "last",
                },
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="publication",
                canonical_name="Unrelated publication",
                aliases=[],
                properties={},
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="author",
                version=1,
                enabled=True,
                strategy="deterministic_only",
                identifier_role_config={
                    "namespaces": [
                        {
                            "namespace": "openalex_author_id",
                            "role": "entity_unique",
                        }
                    ]
                },
            ),
        ]
    )
    db_session.commit()

    payload = collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
        sample_size=5,
    )

    row = payload["entity_types"][0]
    scoped_targets = row["scoped_unresolved_targets"]
    assert scoped_targets["total_scoped_unresolved_target_entities"] == 2
    assert scoped_targets["mapping_count"] == 1
    assert scoped_targets["entities_with_source_identity_key"] == 1
    assert scoped_targets["entities_without_source_identity_key"] == 1
    mapping_payload = scoped_targets["mappings"][0]
    assert mapping_payload["source_mapping_id"] == str(mapping.id)
    assert mapping_payload["source_mapping_status"] == "active"
    assert mapping_payload["source_entity_type"] == "authorship"
    assert mapping_payload["relationship_policies"] == [
        {
            "relationship_type": "authorship_author",
            "target_entity_type": "author",
            "source_columns": ["author_id"],
            "target_identity_columns": ["author_id"],
            "policy_key": "source_authorship_missing_author_id",
            "mode": "scoped_entity",
            "entity_type": "author",
            "name_column": "author_name",
            "identity_columns": ["work_id", "author_name", "author_position"],
        }
    ]
    assert mapping_payload["samples"][0]["tabular_identity"]["author_name"]

    gap_finding = next(
        finding
        for finding in payload["findings"]
        if finding["code"] == "identity_entity_unique_claim_gap"
    )
    assert gap_finding["breakdown"]["scoped_unresolved_target_entities"] == 2
    assert gap_finding["scoped_unresolved_targets"]["mapping_count"] == 1


def _scoped_target_author(
    project: Project,
    *,
    mapping_id: uuid.UUID,
    table_id: uuid.UUID,
    name: str,
    source_identity_key: str | None,
    identity: dict[str, str],
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name=name,
        aliases=[],
        properties={
            "_tabular": {
                "identity": identity,
                "mapping_id": str(mapping_id),
                "datatable_id": str(table_id),
                "relationship_type": "authorship_author",
                "unresolved_target": True,
            }
        },
        source_asset_kind="datatable",
        source_asset_id=table_id,
        source_mapping_id=mapping_id,
        source_identity_key=source_identity_key,
    )
