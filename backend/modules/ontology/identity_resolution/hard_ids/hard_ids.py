"""Set-based hard-identifier candidate generation."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.hard_ids.multi_hard_id import (
    multi_hard_identifier_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.hard_ids.single_hard_id import (
    single_hard_identifier_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.statistics import (
    HARD_IDENTIFIER_STATISTICS_REFRESHED_PROJECTS_KEY,
    HARD_IDENTIFIER_STATISTICS_TABLES,
    IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY,
    MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH,
    project_entity_count_meets_threshold,
)
from backend.modules.ontology.identity_resolution.types import (
    CandidateBuildResult,
    entity_unique_identifier_namespaces,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import (
        ResolutionRunProgress,
    )


def _hard_identifier_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    pair_actions: dict[str, str],
    persist_candidates: bool = True,
    progress: ResolutionRunProgress | None = None,
) -> CandidateBuildResult:
    """Build hard-ID candidates by grouping identifier claims in the database."""

    hard = entity_unique_identifier_namespaces(contract)
    if not hard:
        return CandidateBuildResult(candidates=[], stats={"skipped": "no_hard_identifiers"})

    _refresh_hard_identifier_query_stats(session, project_id=run.project_id)
    if len(hard) == 1:
        return single_hard_identifier_candidates_from_db(
            session,
            run=run,
            contract=contract,
            namespace=next(iter(hard)),
            pair_actions=pair_actions,
            persist_candidates=persist_candidates,
            progress=progress,
        )
    return multi_hard_identifier_candidates_from_db(
        session,
        run=run,
        contract=contract,
        hard_namespaces=hard,
        pair_actions=pair_actions,
        persist_candidates=persist_candidates,
    )


def _refresh_hard_identifier_query_stats(
    session: Session,
    *,
    project_id: uuid.UUID,
    min_project_entities: int = MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH,
) -> None:
    identity_refreshed_projects = session.info.get(
        IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY,
        set(),
    )
    if project_id in identity_refreshed_projects:
        return
    hard_identifier_refreshed_projects = session.info.setdefault(
        HARD_IDENTIFIER_STATISTICS_REFRESHED_PROJECTS_KEY,
        set(),
    )
    if project_id in hard_identifier_refreshed_projects:
        return
    if not project_entity_count_meets_threshold(
        session,
        project_id=project_id,
        min_project_entities=min_project_entities,
    ):
        hard_identifier_refreshed_projects.add(project_id)
        return
    for table_name in HARD_IDENTIFIER_STATISTICS_TABLES:
        analyze_table(session, table_name)
    hard_identifier_refreshed_projects.add(project_id)
