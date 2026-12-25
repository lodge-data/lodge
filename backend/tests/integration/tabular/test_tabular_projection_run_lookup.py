"""A mapping's status finds the projection run of its last materialization.

The lookup matches ``metadata_json ->> 'tabular_materialization_run_id'`` so it
can use ``ix_ontology_projection_runs_tabular_run``; a containment test could
not, and every project mapping list paid a tenant-wide scan per mapping.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.tabular_ontology.common import _projection_run_for_materialization
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _run(project: Project, *, materialization_run_id: uuid.UUID, started: datetime):
    source_id = uuid.uuid4()
    return OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=source_id,
        projector_id=f"tabular_agent_entity_projector:{source_id}",
        write_scope=f"tabular-agent:{source_id}",
        started_at=started,
        metadata_json={"tabular_materialization_run_id": str(materialization_run_id)},
    )


def test_finds_the_newest_run_for_that_materialization(
    db_session: Session, project: Project
) -> None:
    wanted, other = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(timezone.utc)
    older = _run(project, materialization_run_id=wanted, started=now - timedelta(minutes=5))
    newer = _run(project, materialization_run_id=wanted, started=now)
    unrelated = _run(project, materialization_run_id=other, started=now + timedelta(minutes=1))
    db_session.add_all([older, newer, unrelated])
    db_session.flush()

    found = _projection_run_for_materialization(
        db_session, materialization_run_id=wanted, tenant_id=project.tenant_id
    )

    assert found is not None and found.id == newer.id
    assert (
        _projection_run_for_materialization(
            db_session, materialization_run_id=uuid.uuid4(), tenant_id=project.tenant_id
        )
        is None
    )


def test_lookup_plans_through_the_tabular_run_index(db_session: Session) -> None:
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(
        db_session.execute(
            text(
                "EXPLAIN SELECT id FROM ontology_projection_runs "
                "WHERE (metadata_json ->> 'tabular_materialization_run_id') = :id"
            ),
            {"id": str(uuid.uuid4())},
        ).scalars()
    )
    assert "ix_ontology_projection_runs_tabular_run" in plan
