"""Source-defined semantic fact-lift lane for ontology stress fixtures."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.e2e_scale.progress import (
    ScaleProgressCallback,
    emit_progress,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    semantic_fact_lift_projector_id,
    tabular_relationship_projector_id,
)
from backend.modules.ontology.stress_fixture.lanes import (
    create_lane_mapping,
    create_stress_dataframe_table,
    materialize_lane_mapping,
)
from backend.modules.ontology.stress_fixture.semantic.config import (
    author_mapping_config,
    fact_mapping_config,
    publication_mapping_config,
)
from backend.modules.ontology.stress_fixture.semantic.frames import (
    author_rows_dataframe,
    fact_rows_dataframe,
    publication_rows_dataframe,
)
from backend.modules.ontology.stress_fixture.semantic.progress import (
    materialization_run_progress_payload,
    timed_semantic_stage,
)

_LANE_SOURCE = "ontology_stress_fixture.semantic_fact_lift"


def materialize_semantic_fact_lift_lane(
    session: Session,
    *,
    project: Project,
    config: Any,
    progress_callback: ScaleProgressCallback | None = None,
) -> dict[str, Any]:
    """Materialize an optional full DataTable -> mapping -> semantic lift path."""

    if config.semantic_fact_lift_rows <= 0:
        return {"enabled": False, "fact_rows": 0}

    fact_rows = int(config.semantic_fact_lift_rows)
    author_rows = max(1, min(config.author_groups, fact_rows))
    publication_rows = max(1, min(config.publication_groups, fact_rows))
    source_prefix = f"ontology_stress_fixture/{config.batch_tag}/semantic_fact_lift"
    batch_key = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"lodge:ontology-stress-fixture:semantic:{project.id}:{config.batch_tag}",
    ).hex[:8]
    started_at = time.perf_counter()
    stage_timings_sec: dict[str, float] = {}

    emit_progress(
        progress_callback,
        stage="semantic_fact_lift",
        status="started",
        fact_rows=fact_rows,
        author_rows=author_rows,
        publication_rows=publication_rows,
    )
    author_table = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="create_author_table",
        action=lambda: _create_stress_dataframe_table(
            session,
            project=project,
            display_name=f"stress_sf_{batch_key}_authors",
            source_path=f"{source_prefix}/authors",
            pk_columns=["orcid"],
            df=author_rows_dataframe(author_rows),
        ),
        completion_payload=lambda table: {"datatable_id": str(table.id)},
    )
    publication_table = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="create_publication_table",
        action=lambda: _create_stress_dataframe_table(
            session,
            project=project,
            display_name=f"stress_sf_{batch_key}_publications",
            source_path=f"{source_prefix}/publications",
            pk_columns=["doi"],
            df=publication_rows_dataframe(publication_rows),
        ),
        completion_payload=lambda table: {"datatable_id": str(table.id)},
    )
    fact_table = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="create_fact_table",
        action=lambda: _create_stress_dataframe_table(
            session,
            project=project,
            display_name=f"stress_sf_{batch_key}_facts",
            source_path=f"{source_prefix}/facts",
            pk_columns=["fact_key"],
            df=fact_rows_dataframe(
                fact_rows=fact_rows,
                author_rows=author_rows,
                publication_rows=publication_rows,
            ),
        ),
        completion_payload=lambda table: {"datatable_id": str(table.id)},
    )

    author_mapping, publication_mapping, fact_mapping = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="create_mappings",
        action=lambda: _create_semantic_fact_lift_mappings(
            session,
            project=project,
            author_table=author_table,
            publication_table=publication_table,
            fact_table=fact_table,
        ),
        completion_payload=lambda mappings: {
            "mapping_ids": [str(mapping.id) for mapping in mappings]
        },
    )

    author_run = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="materialize_author_mapping",
        action=lambda: _materialize_mapping(
            session,
            mapping=author_mapping,
            datatable=author_table,
            tenant_id=project.tenant_id,
        ),
        completion_payload=materialization_run_progress_payload,
    )
    publication_run = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="materialize_publication_mapping",
        action=lambda: _materialize_mapping(
            session,
            mapping=publication_mapping,
            datatable=publication_table,
            tenant_id=project.tenant_id,
        ),
        completion_payload=materialization_run_progress_payload,
    )
    fact_run = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="materialize_fact_mapping",
        action=lambda: _materialize_mapping(
            session,
            mapping=fact_mapping,
            datatable=fact_table,
            tenant_id=project.tenant_id,
        ),
        completion_payload=materialization_run_progress_payload,
    )
    session.flush()
    relationship_contributions = timed_semantic_stage(
        stage_timings_sec,
        progress_callback=progress_callback,
        semantic_stage="relationship_contribution_counts",
        action=lambda: _source_defined_relationship_counts(
            session,
            project=project,
            fact_mapping=fact_mapping,
        ),
        completion_payload=lambda counts: {
            "tabular_relationship_join": counts["tabular_relationship_join"],
            "semantic_fact_lift": counts["semantic_fact_lift"],
        },
    )
    stage_timings_sec["total"] = _elapsed_sec(started_at)
    emit_progress(
        progress_callback,
        stage="semantic_fact_lift",
        status="completed",
        duration_sec=stage_timings_sec["total"],
        fact_rows=fact_rows,
        author_rows=author_rows,
        publication_rows=publication_rows,
        relationship_contributions=relationship_contributions,
    )

    return {
        "enabled": True,
        "fact_rows": fact_rows,
        "author_rows": author_rows,
        "publication_rows": publication_rows,
        "datatable_ids": {
            "authors": str(author_table.id),
            "publications": str(publication_table.id),
            "facts": str(fact_table.id),
        },
        "mapping_ids": {
            "authors": str(author_mapping.id),
            "publications": str(publication_mapping.id),
            "facts": str(fact_mapping.id),
        },
        "materialization_runs": {
            "authors": _run_payload(session, author_run),
            "publications": _run_payload(session, publication_run),
            "facts": _run_payload(session, fact_run),
        },
        "relationship_contributions": relationship_contributions,
        "stage_timings_sec": stage_timings_sec,
    }


def _create_stress_dataframe_table(
    session: Session,
    *,
    project: Project,
    display_name: str,
    source_path: str,
    pk_columns: list[str],
    df: pd.DataFrame,
) -> DataTable:
    return create_stress_dataframe_table(
        session,
        project=project,
        display_name=display_name,
        source=_LANE_SOURCE,
        source_path=source_path,
        pk_columns=pk_columns,
        df=df,
    )


def _create_mapping(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    name: str,
    config: dict[str, Any],
) -> TabularOntologyMapping:
    return create_lane_mapping(
        session,
        project=project,
        datatable=datatable,
        name=name,
        config=config,
    )


def _create_semantic_fact_lift_mappings(
    session: Session,
    *,
    project: Project,
    author_table: DataTable,
    publication_table: DataTable,
    fact_table: DataTable,
) -> tuple[TabularOntologyMapping, TabularOntologyMapping, TabularOntologyMapping]:
    author_mapping = _create_mapping(
        session,
        project=project,
        datatable=author_table,
        name="Stress semantic author mapping",
        config=author_mapping_config(),
    )
    publication_mapping = _create_mapping(
        session,
        project=project,
        datatable=publication_table,
        name="Stress semantic publication mapping",
        config=publication_mapping_config(),
    )
    fact_mapping = _create_mapping(
        session,
        project=project,
        datatable=fact_table,
        name="Stress semantic authorship fact mapping",
        config=fact_mapping_config(
            author_mapping=author_mapping,
            publication_mapping=publication_mapping,
        ),
    )
    return author_mapping, publication_mapping, fact_mapping


def _materialize_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMaterializationRun:
    return materialize_lane_mapping(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        source=_LANE_SOURCE,
        failure_label="semantic fact-lift stress",
    )


def _source_defined_relationship_counts(
    session: Session,
    *,
    project: Project,
    fact_mapping: TabularOntologyMapping,
) -> dict[str, int]:
    row = session.execute(
        text(
            """
            SELECT
              count(*) FILTER (
                WHERE projector_id = :tabular_projector_id
              )::bigint AS tabular_relationship_join,
              count(*) FILTER (
                WHERE projector_id = :semantic_projector_id
              )::bigint AS semantic_fact_lift
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
              AND c.status = 'active'
              AND c.relationship_type IN (
                'stress_fact_author',
                'stress_fact_publication',
                'stress_semantic_authored'
              )
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "tabular_projector_id": tabular_relationship_projector_id(fact_mapping.id),
            "semantic_projector_id": semantic_fact_lift_projector_id(
                fact_mapping.id,
                "stress_authored_publication",
            ),
        },
    ).one()
    return {
        "tabular_relationship_join": int(row.tabular_relationship_join or 0),
        "semantic_fact_lift": int(row.semantic_fact_lift or 0),
    }


def _run_payload(session: Session, run: TabularOntologyMaterializationRun) -> dict[str, Any]:
    stmt = (
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == run.project_id)
        .where(
            col(OntologyProjectionRun.metadata_json)["tabular_materialization_run_id"].astext
            == str(run.id)
        )
        .order_by(col(OntologyProjectionRun.created_at).desc())
        .limit(1)
    )
    if run.tenant_id is None:
        stmt = stmt.where(col(OntologyProjectionRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyProjectionRun.tenant_id) == run.tenant_id)
    projection_run = session.exec(stmt).one_or_none()
    return {
        "id": str(run.id),
        "status": run.status,
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
        "stage_timings_sec": (
            dict(
                (projection_run.metadata_json or {}).get(
                    "tabular_materialization_stage_timings_sec"
                )
                or {}
            )
            if projection_run is not None
            else {}
        ),
        "semantic_fact_lift_summary": (
            dict((projection_run.metadata_json or {}).get("semantic_fact_lift_summary") or {})
            if projection_run is not None
            else {}
        ),
    }


def _elapsed_sec(started_at: float) -> float:
    return round(time.perf_counter() - started_at, 3)


__all__ = ["materialize_semantic_fact_lift_lane"]
