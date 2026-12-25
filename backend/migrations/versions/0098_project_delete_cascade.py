"""project deletion: ON DELETE CASCADE / SET NULL across the dependency tree

Revision ID: 0097
Revises: 0096
Create Date: 2026-04-27 14:00:00.000000

``DELETE FROM projects WHERE id = ?`` failed with 500 in the API
because ~16 child tables referenced ``projects.id`` with the default
``NO ACTION`` rule. The first child row hit (typically ``documents``)
raised an integrity error and aborted the whole delete. Several
grandchildren (``messages.conversation_id``, ``document_chunks``,
``pipeline_audit``, etc.) carried the same problem one layer down, so
even adding CASCADE on the immediate children alone would have
re-failed at the next layer.

This migration retiers every FK in the project-deletion subtree to
the right semantics:

- **CASCADE** for project-scoped operational + content rows
  (conversations, documents, data_tables, pipeline_runs and all
  their descendants). When the project goes, these go with it. The
  delete_project endpoint already pre-purges object-storage blobs
  for documents and data_tables before the cascade fires, so no
  orphan PHI is left behind.
- **SET NULL** for the audit trail (``domain_events.project_id``).
  The deletion event itself must survive the project that triggered
  it, since the audit log is the operator's evidence that the
  cleanup ran.
- **SET NULL** for cross-project lineage references
  (``conversations.seeded_from_artifact_id``,
  ``published_datasets.parent_publication_id``). A conversation in
  project B that was once seeded from project A's published dataset
  should keep working when A is deleted; it just forgets the seed
  link. Same for the version chain across projects.

The two ``RESTRICT`` rules (``qualitative_segments.snapshot_id``,
``qualitative_workspace_documents.snapshot_id``) become CASCADE for
the same reason: when their snapshot is being deleted via the
workspace-id cascade, they need to go away in the same statement
instead of blocking it.

Existing rows are unaffected — only future deletes propagate
differently.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0098"
down_revision: Union[str, None] = "0097"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (table, fk_name, column, ref_table, ref_column, ondelete)
_PROJECT_CASCADE: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "asset_custom_field_values",
        "asset_custom_field_values_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    ("asset_notes", "asset_notes_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    ("asset_tags", "asset_tags_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    (
        "connector_configs",
        "connector_configs_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    ("conversations", "conversations_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    ("data_tables", "data_tables_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    ("documents", "documents_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    ("entities", "entities_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    (
        "entity_relationships",
        "entity_relationships_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    ("glossary_terms", "glossary_terms_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    ("ingestion_jobs", "ingestion_jobs_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    (
        "network_workspaces",
        "network_workspaces_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    (
        "ontology_schemas",
        "ontology_schemas_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    ("pipeline_runs", "pipeline_runs_project_id_fkey", "project_id", "projects", "id", "CASCADE"),
    (
        "qualitative_workspaces",
        "qualitative_workspaces_project_id_fkey",
        "project_id",
        "projects",
        "id",
        "CASCADE",
    ),
    ("domain_events", "domain_events_project_id_fkey", "project_id", "projects", "id", "SET NULL"),
)

_GRANDCHILD_CASCADE: tuple[tuple[str, str, str, str, str, str], ...] = (
    # conversations -> messages, workspace_snapshots
    (
        "messages",
        "messages_conversation_id_fkey",
        "conversation_id",
        "conversations",
        "id",
        "CASCADE",
    ),
    (
        "workspace_snapshots",
        "workspace_snapshots_conversation_id_fkey",
        "conversation_id",
        "conversations",
        "id",
        "CASCADE",
    ),
    # documents -> chunks + qualitative snapshots/workspace docs
    (
        "document_chunks",
        "document_chunks_document_id_fkey",
        "document_id",
        "documents",
        "id",
        "CASCADE",
    ),
    (
        "qualitative_document_snapshots",
        "qualitative_document_snapshots_document_id_fkey",
        "document_id",
        "documents",
        "id",
        "CASCADE",
    ),
    (
        "qualitative_workspace_documents",
        "qualitative_workspace_documents_document_id_fkey",
        "document_id",
        "documents",
        "id",
        "CASCADE",
    ),
    # pipeline_runs -> materializations, audit, outputs
    (
        "asset_materializations",
        "asset_materializations_run_id_fkey",
        "run_id",
        "pipeline_runs",
        "id",
        "CASCADE",
    ),
    ("pipeline_audit", "pipeline_audit_run_id_fkey", "run_id", "pipeline_runs", "id", "CASCADE"),
    (
        "pipeline_run_outputs",
        "pipeline_run_outputs_pipeline_run_id_fkey",
        "pipeline_run_id",
        "pipeline_runs",
        "id",
        "CASCADE",
    ),
    # qualitative_document_snapshots -> segments, workspace_documents (was RESTRICT)
    (
        "qualitative_segments",
        "qualitative_segments_snapshot_id_fkey",
        "snapshot_id",
        "qualitative_document_snapshots",
        "id",
        "CASCADE",
    ),
    (
        "qualitative_workspace_documents",
        "qualitative_workspace_documents_snapshot_id_fkey",
        "snapshot_id",
        "qualitative_document_snapshots",
        "id",
        "CASCADE",
    ),
)

_CROSS_PROJECT_SET_NULL: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "conversations",
        "conversations_seeded_from_artifact_id_fkey",
        "seeded_from_artifact_id",
        "published_datasets",
        "id",
        "SET NULL",
    ),
    (
        "published_datasets",
        "published_datasets_parent_publication_id_fkey",
        "parent_publication_id",
        "published_datasets",
        "id",
        "SET NULL",
    ),
)

# Original delete rules so downgrade restores prior behavior.
_ORIGINAL: dict[str, str] = {
    # All project_id FKs were NO ACTION except notifications (already SET NULL, untouched).
    **{name: "NO ACTION" for _, name, *_ in _PROJECT_CASCADE},
    # All grandchildren were NO ACTION except the two qualitative snapshot RESTRICTs.
    **{name: "NO ACTION" for _, name, *_ in _GRANDCHILD_CASCADE},
    "qualitative_segments_snapshot_id_fkey": "RESTRICT",
    "qualitative_workspace_documents_snapshot_id_fkey": "RESTRICT",
    # Cross-project links were NO ACTION.
    **{name: "NO ACTION" for _, name, *_ in _CROSS_PROJECT_SET_NULL},
}


def _retier(
    table: str,
    fk_name: str,
    column: str,
    ref_table: str,
    ref_column: str,
    ondelete: str,
) -> None:
    op.drop_constraint(fk_name, table, type_="foreignkey")
    op.create_foreign_key(
        fk_name,
        table,
        ref_table,
        [column],
        [ref_column],
        ondelete=ondelete,
    )


def upgrade() -> None:
    for spec in _PROJECT_CASCADE:
        _retier(*spec)
    for spec in _GRANDCHILD_CASCADE:
        _retier(*spec)
    for spec in _CROSS_PROJECT_SET_NULL:
        _retier(*spec)


def downgrade() -> None:
    for spec in _CROSS_PROJECT_SET_NULL + _GRANDCHILD_CASCADE + _PROJECT_CASCADE:
        table, fk_name, column, ref_table, ref_column, _ = spec
        original = _ORIGINAL[fk_name]
        op.drop_constraint(fk_name, table, type_="foreignkey")
        if original == "NO ACTION":
            # NO ACTION is the default; create_foreign_key without
            # ondelete reproduces it.
            op.create_foreign_key(
                fk_name,
                table,
                ref_table,
                [column],
                [ref_column],
            )
        else:
            op.create_foreign_key(
                fk_name,
                table,
                ref_table,
                [column],
                [ref_column],
                ondelete=original,
            )
