"""A pipeline step reports an operator's pause instead of raising out of its tick."""

from __future__ import annotations

from sqlmodel import col, select

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.managed_pipelines.ontology.readiness import (
    advance_mapping_request,
    mapping_request,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    AUTOMATIC_REFRESH_PAUSED_MESSAGE,
)
from backend.modules.ontology.tabular_mapping.refresh_pause import (
    set_automatic_refresh_paused,
)
from backend.tests.unit.ontology.test_pipeline_ontology_readiness import _pipeline, _source_mapping


def test_a_paused_mapping_fails_the_pipeline_step_with_the_reason(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    set_automatic_refresh_paused(
        db_session, mapping=mapping, tenant_id=project.tenant_id, actor_id=None, paused=True
    )
    db_session.flush()
    run = _pipeline(db_session, project)
    planned = mapping_request(
        db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )

    result = advance_mapping_request(db_session, run=run, evidence=planned)

    assert result["status"] == "failed"
    assert result["reason"] == AUTOMATIC_REFRESH_PAUSED_MESSAGE
    assert (
        db_session.exec(
            select(TabularOntologyMaterializationRun).where(
                col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
            )
        ).all()
        == []
    )
