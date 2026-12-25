"""Set-based row insertion for generated ontology stress fixtures."""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation, current_project_branch_id
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.progress import ScaleProgressCallback, emit_progress
from backend.modules.ontology.stress_fixture.probabilistic import (
    probabilistic_fixture_enabled,
    probabilistic_fixture_sql_statement_steps,
)
from backend.modules.ontology.stress_fixture.sql import (
    SOURCE_ASSET_KIND,
    fixture_counts_sql,
    fixture_sql_statement_steps,
)


def insert_fixture_rows(
    session: Session,
    *,
    project: Project,
    config: Any,
    namespaces: dict[str, uuid.UUID],
    progress_callback: ScaleProgressCallback | None = None,
) -> tuple[dict[str, int], dict[str, float]]:
    if current_project_branch_id() is not None:
        raise BranchScopeViolation(
            "ontology stress-fixture bulk SQL is Main-only and cannot run in a project branch"
        )
    params = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "batch_tag": config.batch_tag,
        "source_asset_id": config.effective_source_asset_id,
        "author_groups": config.author_groups,
        "author_duplicates": config.author_duplicates,
        "publication_groups": config.publication_groups,
        "publication_duplicates": config.publication_duplicates,
        "institution_groups": config.institution_groups,
        "institution_duplicates": config.institution_duplicates,
        "relationships": config.relationships,
        "derived_mentions": config.derived_mentions,
        "same_name_author_groups": config.same_name_author_groups,
        "pseudonym_author_groups": config.pseudonym_author_groups,
        "publication_conflict_groups": config.publication_conflict_groups,
        "probabilistic_groups": config.probabilistic_groups,
        "probabilistic_duplicates": config.probabilistic_duplicates,
        "probabilistic_review_groups": config.probabilistic_review_groups,
        "probabilistic_pseudonym_groups": config.probabilistic_pseudonym_groups,
        "orcid_namespace_id": namespaces["orcid"],
        "doi_namespace_id": namespaces["doi"],
        "pmid_namespace_id": namespaces["pmid"],
        "ror_namespace_id": namespaces["ror_id"],
        "wikidata_namespace_id": namespaces["wikidata_qid"],
    }
    sql_stage_timings: dict[str, float] = {}
    statement_steps = list(fixture_sql_statement_steps())
    if probabilistic_fixture_enabled(config):
        statement_steps.extend(probabilistic_fixture_sql_statement_steps())
    for stage_name, statement in statement_steps:
        stage_started = time.perf_counter()
        emit_progress(
            progress_callback,
            stage="fixture_sql",
            status="started",
            sql_stage=stage_name,
        )
        try:
            session.execute(text(statement), params)
        finally:
            elapsed = round(time.perf_counter() - stage_started, 3)
            sql_stage_timings[stage_name] = elapsed
            emit_progress(
                progress_callback,
                stage="fixture_sql",
                status="completed",
                sql_stage=stage_name,
                duration_sec=elapsed,
            )
    counts_started = time.perf_counter()
    emit_progress(
        progress_callback,
        stage="fixture_sql",
        status="started",
        sql_stage="fixture_counts",
    )
    counts = fixture_counts(session, project=project, batch_tag=config.batch_tag)
    elapsed = round(time.perf_counter() - counts_started, 3)
    sql_stage_timings["fixture_counts"] = elapsed
    emit_progress(
        progress_callback,
        stage="fixture_sql",
        status="completed",
        sql_stage="fixture_counts",
        duration_sec=elapsed,
    )
    return counts, sql_stage_timings


def fixture_counts(
    session: Session,
    *,
    project: Project,
    batch_tag: str,
) -> dict[str, int]:
    row = session.execute(
        text(fixture_counts_sql()),
        {"project_id": project.id, "tenant_id": project.tenant_id, "batch_tag": batch_tag},
    ).one()
    return {key: int(getattr(row, key) or 0) for key in row._fields}


__all__ = ["SOURCE_ASSET_KIND", "fixture_counts", "insert_fixture_rows"]
