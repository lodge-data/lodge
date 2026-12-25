"""A merged branch's unchanged entity values still belong to Main."""

import uuid

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.property_writeback_runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.tests.support.main_membership import create_branch, join_main


def test_writeback_repairs_missing_typed_value_on_merged_main(
    db_session: Session, project: Project, monkeypatch
) -> None:
    branch = create_branch(db_session, project, "Merged value")
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="state",
        canonical_name="Ohio",
        properties={"risk_score": 74},
    )
    with selected_branch_scope(branch.id):
        db_session.add(entity)
        db_session.flush()
    join_main(db_session, project, branch)
    db_session.commit()
    requests = []
    monkeypatch.setattr(
        runtime,
        "enqueue_network_projection_recompute",
        lambda session, **kwargs: requests.append(kwargs),
    )

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=runtime.PropertyWritebackSettings(
            entity_type="state",
            property_name="risk_score",
            value_field="score",
            match_by="name",
            match_field="name",
            match_property=None,
        ),
        rows=[{"name": "Ohio", "score": 74}],
        producer=runtime.WritebackProducer(
            definition_id=uuid.uuid4(), run_id=uuid.uuid4(), node_key="score", actor_id=None
        ),
    )
    db_session.commit()

    typed = db_session.exec(
        select(OntologyPropertyValue)
        .where(col(OntologyPropertyValue.entity_id) == entity.id)
        .where(col(OntologyPropertyValue.property_name) == "risk_score")
    ).one()
    assert (result.written, result.unchanged) == (0, 1)
    assert typed.value_number == 74
    assert len(requests) == 1
