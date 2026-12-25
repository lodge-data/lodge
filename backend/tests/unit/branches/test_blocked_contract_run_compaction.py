from __future__ import annotations

import uuid
from datetime import timedelta

from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.asset_contracts.blocked import LAST_BLOCKED_AT_KEY, REPEAT_COUNT_KEY
from backend.modules.ontology.asset_contracts.blocked_compaction import (
    blocked_sources,
    compact_source,
)


def _run(project: Project, source: uuid.UUID, minute: int, *, blocked: bool = True, blockers=None):
    return OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=source,
        projector_id="ontology_contract" if blocked else "tabular_entity_projector:x",
        write_scope=f"contract:datatable:{source}:tabular_ontology",
        status="blocked" if blocked else "completed",
        started_at=utcnow() - timedelta(minutes=100 - minute),
        metadata_json={"contract_blockers": blockers or ["No mapping."]} if blocked else {},
    )


def _runs(session: Session, source: uuid.UUID) -> list[OntologyProjectionRun]:
    return list(
        session.exec(
            select(OntologyProjectionRun)
            .where(OntologyProjectionRun.source_asset_id == source)
            .order_by(OntologyProjectionRun.started_at)
        ).all()
    )


def test_each_streak_folds_into_its_first_run(db_session: Session, project: Project):
    source = uuid.uuid4()
    runs = [
        _run(project, source, 1),
        _run(project, source, 2),
        _run(project, source, 3),
        _run(project, source, 4, blocked=False),
        _run(project, source, 5),
        _run(project, source, 6),
        _run(project, source, 7, blockers=["Mapping is stale."]),
    ]
    db_session.add_all(runs)
    db_session.commit()
    ids = [run.id for run in runs]
    last_of_first_streak = runs[2].started_at

    (found,) = [item for item in blocked_sources(db_session) if item.source_asset_id == source]
    result = compact_source(db_session, found)
    db_session.commit()

    assert result.runs_deleted == 3
    assert result.streaks_folded == 2
    remaining = _runs(db_session, source)
    # Each streak keeps its first run, so started_at stays when the block began.
    assert [run.id for run in remaining] == [ids[0], ids[3], ids[4], ids[6]]
    db_session.refresh(remaining[0])
    assert remaining[0].metadata_json[REPEAT_COUNT_KEY] == 3
    assert (
        remaining[0]
        .metadata_json[LAST_BLOCKED_AT_KEY]
        .startswith(last_of_first_streak.isoformat()[:19])
    )
    assert remaining[2].metadata_json[REPEAT_COUNT_KEY] == 2
    assert REPEAT_COUNT_KEY not in remaining[3].metadata_json

    again = compact_source(db_session, found)
    db_session.commit()
    assert again.runs_deleted == 0
    db_session.refresh(remaining[0])
    assert remaining[0].metadata_json[REPEAT_COUNT_KEY] == 3
