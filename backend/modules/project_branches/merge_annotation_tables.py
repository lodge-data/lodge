"""Which annotation tables a merge carries to Main, and how each names its asset.

``merge_annotations`` promotes them; this module only describes them, so the
contracts and the retroactive repair read one list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import SQLModel

from backend.core.ontology.branch_visibility import main_owned_sql

Policy = Literal["branch", "main", "append"]


@dataclass(frozen=True)
class AnnotationTable:
    """How a table names its asset, and who keeps a key both sides hold."""

    policy: Policy
    id_column: str = "asset_id"
    #: The column holding the asset's kind, or ``kind`` for a single-kind table.
    kind_column: str | None = "asset_kind"
    kind: str | None = None
    #: ``(table, column)`` rows that name this table's rows: a Main row the
    #: branch's replaces hands them to the branch's row before it is deleted.
    referenced_by: tuple[tuple[str, str], ...] = ()
    #: The parent's table when it is not an asset kind (runs, projects).
    parent_table: str | None = None
    #: Re-point working-copy ids; off where a copy's rows describe the copy
    #: (a copied automation's runs ran the copy's graph).
    remap: bool = True
    #: More conditions a row must meet (SQL on ``annotation``).
    where: str = ""
    #: Which of Main's rows with the same key the branch's replaces (policy
    #: ``branch``); a Main row it does not replace keeps the key.
    replace_where: str = "TRUE"
    #: A row naming no parent (a project-wide default) is promoted too.
    null_parent: bool = False
    #: In a retroactive promotion (``Retroactive``), a Main row edited after the
    #: member joined keeps its key: it is newer than the branch's. Off where
    #: Main's row loses whatever its age (an open proposal).
    main_edit_wins: bool = True


_OPERATION_RUNS = "ontology_operation_runs"
_PIPELINE_RUNS = "managed_pipeline_runs"
_MAIN_SITE_MODEL = (
    "EXISTS (SELECT 1 FROM site_model_versions site WHERE site.id = annotation.site_model_id "
    f"AND {main_owned_sql('site', table='site_model_versions')})"
)


def _main_entities(*columns: str) -> str:
    return " AND ".join(
        f"(annotation.{column} IS NULL OR EXISTS (SELECT 1 FROM entities entity "
        f"WHERE entity.id = annotation.{column} AND "
        f"{main_owned_sql('entity', table='entities')}))"
        for column in columns
    )


ANNOTATION_TABLES: dict[str, AnnotationTable] = {
    "asset_avatars": AnnotationTable("branch"),
    "asset_notes": AnnotationTable("branch"),
    "asset_custom_field_values": AnnotationTable("branch"),
    "asset_tags": AnnotationTable("main"),
    "project_asset_pins": AnnotationTable("main"),
    "agent_project_assets": AnnotationTable("append"),
    # An asset's quality and health children, and bookmarks. They are the
    # asset's own state, but written by id like the annotations above (a
    # branch route accepts the working copy's id or the Main id), so they
    # promote the same way on every Main-visible asset.
    "asset_health": AnnotationTable("branch"),
    "data_quality_rules": AnnotationTable("branch", referenced_by=(("quality_runs", "rule_id"),)),
    "quality_runs": AnnotationTable("append"),
    "user_asset_bookmarks": AnnotationTable("main"),
    "document_workspace_attachments": AnnotationTable(
        "append", id_column="workspace_id", kind_column=None, kind="document_workspace"
    ),
    # Configuration of how a source projects: a Main-visible source's policy,
    # and project-wide defaults (no source). The branch's is the newer edit.
    "ontology_projection_policies": AnnotationTable(
        "branch",
        id_column="source_asset_id",
        kind_column="source_asset_kind",
        null_parent=True,
    ),
    # Run history of a promoted automation, connector or transform: what its
    # page, its graph's last-run outputs, start-from-node reuse and
    # connector-completion triggers read. A copied automation's runs ran the
    # copy's graph (its nodes are recreated on Main), so they stay behind.
    "managed_pipeline_runs": AnnotationTable(
        "main", id_column="definition_id", kind_column=None, kind="workflow_automation", remap=False
    ),
    "managed_pipeline_run_nodes": AnnotationTable(
        "main", id_column="run_id", kind_column=None, parent_table=_PIPELINE_RUNS, remap=False
    ),
    "managed_pipeline_run_events": AnnotationTable(
        "append", id_column="run_id", kind_column=None, parent_table=_PIPELINE_RUNS, remap=False
    ),
    "managed_pipeline_backfills": AnnotationTable(
        "append",
        id_column="definition_id",
        kind_column=None,
        kind="workflow_automation",
        remap=False,
    ),
    "ingestion_jobs": AnnotationTable(
        "append",
        id_column="connector_id",
        kind_column=None,
        kind="connector",
        where="annotation.job_type = 'connector_sync'",
    ),
    "transform_usage_events": AnnotationTable(
        "append", id_column="transform_id", kind_column=None, kind="transform"
    ),
    # Evidence and decisions of promoted operation runs.
    "engineering_verification_dispositions": AnnotationTable(
        "main",
        id_column="operation_run_id",
        kind_column=None,
        parent_table=_OPERATION_RUNS,
        remap=False,
    ),
    "spatial_world_snapshots": AnnotationTable(
        "append",
        id_column="source_operation_run_id",
        kind_column=None,
        parent_table=_OPERATION_RUNS,
        remap=False,
        where=_MAIN_SITE_MODEL,
    ),
    "spatial_coverage_evidence": AnnotationTable(
        "main",
        id_column="source_operation_run_id",
        kind_column=None,
        parent_table=_OPERATION_RUNS,
        remap=False,
        where=f"{_MAIN_SITE_MODEL} AND {_main_entities('frame_entity_id', 'observer_entity_id')}",
    ),
    # An object's state history, for states Main shows; a transition an
    # operation made reaches Main with the run.
    "ontology_object_state_transitions": AnnotationTable(
        "append",
        id_column="entity_id",
        kind_column=None,
        kind="entity",
        where=(
            "(annotation.operation_run_id IS NULL OR EXISTS (SELECT 1 FROM "
            f"{_OPERATION_RUNS} run WHERE run.id = annotation.operation_run_id "
            f"AND {main_owned_sql('run', table=_OPERATION_RUNS)}))"
        ),
    ),
    # Extraction items parked for vocabulary review, of promoted sources.
    "ontology_raw_observations": AnnotationTable(
        "append", id_column="source_asset_id", kind_column="source_asset_kind"
    ),
    # Document extractions held for review, of promoted documents: a pending
    # one is reviewed on Main, a decided one is the audit of graph content the
    # merge promotes.
    "ontology_extraction_reviews": AnnotationTable(
        "append", id_column="document_id", kind_column=None, kind="document"
    ),
    # Reviewed graph facts: a rejection must keep suppressing the fact on
    # Main. The key hashes the endpoint ids, so a proposal naming a working
    # copy stays behind; a branch decision replaces Main's open proposal.
    "ontology_graph_fact_proposals": AnnotationTable(
        "branch",
        id_column="project_id",
        kind_column=None,
        parent_table="projects",
        remap=False,
        where=_main_entities("target_entity_id", "from_entity_id", "to_entity_id"),
        replace_where="main.status = 'proposed'",
        main_edit_wins=False,
    ),
}


def natural_key(table_name: str, id_column: str = "asset_id") -> tuple[str, ...]:
    """The table's labelled unique key on its asset, without the label; () if none."""

    table = SQLModel.metadata.tables[table_name]
    keys = [
        tuple(column.name for column in item.columns)
        for item in (*table.constraints, *table.indexes)
        if isinstance(item, UniqueConstraint) or (isinstance(item, Index) and item.unique)
    ]
    for key in keys:
        if "project_branch_id" in key and id_column in key:
            return tuple(column for column in key if column != "project_branch_id")
    return ()


__all__ = ["ANNOTATION_TABLES", "AnnotationTable", "Policy", "natural_key"]
