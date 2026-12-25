"""scalable identity resolution and graph revisions

Revision ID: 0223
Revises: 0222
Create Date: 2026-05-29 09:00:00.000000
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0223"
down_revision: Union[str, None] = "0222"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_NAMESPACES: tuple[dict[str, object], ...] = (
    {
        "name": "doi",
        "display_name": "DOI",
        "description": "Digital Object Identifier for publications and datasets.",
        "value_kind": "string",
    },
    {
        "name": "orcid",
        "display_name": "ORCID",
        "description": "ORCID researcher identifier.",
        "value_kind": "string",
    },
    {
        "name": "nct_id",
        "display_name": "ClinicalTrials.gov NCT ID",
        "description": "Clinical trial registry identifier in the NCT namespace.",
        "value_kind": "string",
    },
    {
        "name": "ror_id",
        "display_name": "ROR ID",
        "description": "Research Organization Registry identifier.",
        "value_kind": "string",
    },
    {
        "name": "wikidata_qid",
        "display_name": "Wikidata QID",
        "description": "Wikidata entity identifier.",
        "value_kind": "string",
    },
    {
        "name": "pmid",
        "display_name": "PubMed ID",
        "description": "PubMed publication identifier.",
        "value_kind": "string",
    },
    {
        "name": "openalex_work_id",
        "display_name": "OpenAlex Work ID",
        "description": "OpenAlex work identifier.",
        "value_kind": "string",
    },
    {
        "name": "fda_application_number",
        "display_name": "FDA Application Number",
        "description": "FDA NDA, ANDA, or BLA application identifier.",
        "value_kind": "string",
    },
    {
        "name": "fda_set_id",
        "display_name": "FDA SPL Set ID",
        "description": "FDA structured product labeling set identifier.",
        "value_kind": "string",
    },
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    op.create_table(
        "identity_namespaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("value_kind", sa.String(length=32), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_identity_namespaces_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_identity_namespaces_name", "identity_namespaces", ["name"])
    op.create_index("ix_identity_namespaces_tenant_id", "identity_namespaces", ["tenant_id"])

    op.create_table(
        "entity_resolution_contracts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "hard_identifier_namespaces",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "weak_identifier_namespaces",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "splink_blocking_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "splink_comparison_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("auto_merge_threshold", sa.Float(), nullable=False),
        sa.Column("review_threshold", sa.Float(), nullable=False),
        sa.Column(
            "cannot_link_rules",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "survivorship_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "entity_type_name",
            "version",
            name="uq_entity_resolution_contract_version",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_entity_resolution_contracts_scope",
        "entity_resolution_contracts",
        ["tenant_id", "project_id", "entity_type_name", "enabled"],
    )

    op.create_table(
        "entity_resolution_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_version", sa.Integer(), nullable=False),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("engine", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["entity_resolution_contracts.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_entity_resolution_runs_project_status",
        "entity_resolution_runs",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index("ix_entity_resolution_runs_contract", "entity_resolution_runs", ["contract_id"])

    op.create_table(
        "entity_identifier_claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("namespace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace_name", sa.String(length=80), nullable=False),
        sa.Column("raw_value", sa.Text(), nullable=False),
        sa.Column("normalized_value", sa.String(length=512), nullable=False),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ontology_entity_contribution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("validation_status", sa.String(length=32), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["namespace_id"], ["identity_namespaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["ontology_entity_contribution_id"],
            ["ontology_entity_contributions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["source_materialization_id"],
            ["asset_materializations.id"],
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_entity_identifier_claims_project_namespace_value",
        "entity_identifier_claims",
        ["tenant_id", "project_id", "namespace_name", "normalized_value"],
    )
    op.create_index(
        "ix_entity_identifier_claims_entity",
        "entity_identifier_claims",
        ["tenant_id", "entity_id"],
    )
    op.create_index(
        "ix_entity_identifier_claims_contribution",
        "entity_identifier_claims",
        ["ontology_entity_contribution_id"],
    )
    op.create_index(
        "ix_entity_identifier_claims_revoked",
        "entity_identifier_claims",
        ["revoked_at"],
    )

    op.create_table(
        "entity_resolution_candidates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contract_version", sa.Integer(), nullable=False),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("pair_key", sa.String(length=160), nullable=False),
        sa.Column("source_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("candidate_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_kind", sa.String(length=64), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["candidate_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["entity_resolution_contracts.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["entity_resolution_decisions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["entity_resolution_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "run_id",
            "pair_key",
            "source_kind",
            name="uq_entity_resolution_candidates_run_pair_source",
        ),
    )
    op.create_index(
        "ix_entity_resolution_candidates_run_action",
        "entity_resolution_candidates",
        ["run_id", "action"],
    )
    op.create_index(
        "ix_entity_resolution_candidates_project_pair",
        "entity_resolution_candidates",
        ["tenant_id", "project_id", "pair_key"],
    )
    op.create_index(
        "ix_entity_resolution_candidates_decision",
        "entity_resolution_candidates",
        ["decision_id"],
    )

    op.create_table(
        "entity_graph_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("parent_revision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("label", sa.String(length=256), nullable=True),
        sa.Column("source_kind", sa.String(length=64), nullable=False),
        sa.Column("source_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("graph_signature", sa.String(length=128), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("activated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["activated_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["parent_revision_id"],
            ["entity_graph_revisions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_run_id"],
            ["entity_resolution_runs.id"],
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "revision_number",
            name="uq_entity_graph_revision_number",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_entity_graph_revisions_project_status",
        "entity_graph_revisions",
        ["tenant_id", "project_id", "status"],
    )

    op.create_table(
        "entity_graph_revision_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("canonical_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("member_entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_status", sa.String(length=32), nullable=False),
        sa.Column("source_decision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "entity_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["canonical_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["entity_graph_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_decision_id"],
            ["entity_resolution_decisions.id"],
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "revision_id",
            "member_entity_id",
            name="uq_entity_graph_revision_membership_member",
        ),
    )
    op.create_index(
        "ix_entity_graph_revision_memberships_revision",
        "entity_graph_revision_memberships",
        ["revision_id"],
    )
    op.create_index(
        "ix_entity_graph_revision_memberships_canonical",
        "entity_graph_revision_memberships",
        ["revision_id", "canonical_entity_id"],
    )

    if "active_entity_graph_revision_id" not in {
        item["name"] for item in inspector.get_columns("projects")
    }:
        op.add_column(
            "projects",
            sa.Column(
                "active_entity_graph_revision_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
        op.create_index(
            "ix_projects_active_entity_graph_revision_id",
            "projects",
            ["active_entity_graph_revision_id"],
        )

    _seed_identity_namespaces(bind)
    _create_baseline_revisions(bind)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    project_columns = {item["name"] for item in inspector.get_columns("projects")}
    if "active_entity_graph_revision_id" in project_columns:
        op.drop_index("ix_projects_active_entity_graph_revision_id", table_name="projects")
        op.drop_column("projects", "active_entity_graph_revision_id")

    op.drop_index(
        "ix_entity_graph_revision_memberships_canonical",
        table_name="entity_graph_revision_memberships",
    )
    op.drop_index(
        "ix_entity_graph_revision_memberships_revision",
        table_name="entity_graph_revision_memberships",
    )
    op.drop_table("entity_graph_revision_memberships")

    op.drop_index("ix_entity_graph_revisions_project_status", table_name="entity_graph_revisions")
    op.drop_table("entity_graph_revisions")

    op.drop_index(
        "ix_entity_resolution_candidates_decision",
        table_name="entity_resolution_candidates",
    )
    op.drop_index(
        "ix_entity_resolution_candidates_project_pair",
        table_name="entity_resolution_candidates",
    )
    op.drop_index(
        "ix_entity_resolution_candidates_run_action",
        table_name="entity_resolution_candidates",
    )
    op.drop_table("entity_resolution_candidates")

    op.drop_index("ix_entity_identifier_claims_revoked", table_name="entity_identifier_claims")
    op.drop_index("ix_entity_identifier_claims_contribution", table_name="entity_identifier_claims")
    op.drop_index("ix_entity_identifier_claims_entity", table_name="entity_identifier_claims")
    op.drop_index(
        "ix_entity_identifier_claims_project_namespace_value",
        table_name="entity_identifier_claims",
    )
    op.drop_table("entity_identifier_claims")

    op.drop_index("ix_entity_resolution_runs_contract", table_name="entity_resolution_runs")
    op.drop_index("ix_entity_resolution_runs_project_status", table_name="entity_resolution_runs")
    op.drop_table("entity_resolution_runs")

    op.drop_index("ix_entity_resolution_contracts_scope", table_name="entity_resolution_contracts")
    op.drop_table("entity_resolution_contracts")

    op.drop_index("ix_identity_namespaces_tenant_id", table_name="identity_namespaces")
    op.drop_index("ix_identity_namespaces_name", table_name="identity_namespaces")
    op.drop_table("identity_namespaces")


def _seed_identity_namespaces(bind: sa.Connection) -> None:
    for namespace in DEFAULT_NAMESPACES:
        bind.execute(
            sa.text(
                """
                INSERT INTO identity_namespaces (
                    id, tenant_id, name, display_name, description, value_kind,
                    active, metadata_json, created_at, updated_at
                )
                VALUES (
                    :id, NULL, :name, :display_name, :description, :value_kind,
                    TRUE, '{}'::jsonb, NOW(), NOW()
                )
                ON CONFLICT (tenant_id, name) DO NOTHING
                """
            ),
            {"id": uuid.uuid4(), **namespace},
        )


def _create_baseline_revisions(bind: sa.Connection) -> None:
    projects = list(
        bind.execute(
            sa.text(
                """
                SELECT id, tenant_id
                FROM projects
                WHERE active_entity_graph_revision_id IS NULL
                """
            )
        ).mappings()
    )
    for project in projects:
        revision_id = uuid.uuid4()
        bind.execute(
            sa.text(
                """
                INSERT INTO entity_graph_revisions (
                    id, tenant_id, project_id, revision_number, status, parent_revision_id,
                    label, source_kind, source_run_id, graph_signature, activated_at,
                    created_by, activated_by, metadata_json, created_at, updated_at
                )
                VALUES (
                    :id, :tenant_id, :project_id, 1, 'active', NULL,
                    'Baseline graph revision', 'baseline', NULL, NULL, NOW(),
                    NULL, NULL, '{}'::jsonb, NOW(), NOW()
                )
                """
            ),
            {
                "id": revision_id,
                "tenant_id": project["tenant_id"],
                "project_id": project["id"],
            },
        )
        bind.execute(
            sa.text(
                """
                INSERT INTO entity_graph_revision_memberships (
                    id, tenant_id, project_id, revision_id, canonical_entity_id,
                    member_entity_id, membership_status, source_decision_id,
                    entity_snapshot, created_at, updated_at
                )
                SELECT
                    gen_random_uuid(), tenant_id, project_id, :revision_id, id,
                    id, 'active', NULL,
                    jsonb_build_object(
                        'id', id::text,
                        'entity_type', entity_type,
                        'canonical_name', canonical_name,
                        'aliases', to_jsonb(aliases),
                        'properties', properties
                    ),
                    NOW(), NOW()
                FROM entities
                WHERE project_id = :project_id
                  AND archived_at IS NULL
                """
            ),
            {"revision_id": revision_id, "project_id": project["id"]},
        )
        bind.execute(
            sa.text(
                """
                UPDATE projects
                SET active_entity_graph_revision_id = :revision_id
                WHERE id = :project_id
                """
            ),
            {"revision_id": revision_id, "project_id": project["id"]},
        )
