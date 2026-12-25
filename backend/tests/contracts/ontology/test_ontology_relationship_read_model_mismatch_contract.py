"""Contract coverage for relationship contribution/read-model drift."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.tests.contracts.ontology.network_projection_helpers import (
    seed_fresh_network_projection,
)
from backend.tests.contracts.ontology.test_ontology_e2e_path_contract import (
    _active_revision,
    _entity,
    _mapping,
    _materialization_run,
    _relationship,
    _relationship_contribution,
    _relationship_type,
    _table,
)


def test_e2e_path_audit_fails_relationship_contribution_read_model_mismatch(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=3)
    table = _table(db_session, project)
    mapping = _mapping(
        db_session,
        project=project,
        table=table,
        entity_type="authorship",
        relationship_mappings=[{"relationship_type": "authorship_author"}],
    )
    _materialization_run(db_session, project=project, table=table, mapping=mapping)
    fact = _entity(db_session, project, entity_type="authorship", name="Authorship row")
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    other_author = _entity(db_session, project, entity_type="author", name="Grace Hopper")
    _relationship_type(
        db_session,
        project,
        name="authorship_author",
        from_type="authorship",
        to_type="author",
    )
    edge = _relationship(
        db_session,
        project,
        from_entity=fact,
        to_entity=author,
        relationship_type="authorship_author",
        mapping=mapping,
    )
    contribution = _relationship_contribution(
        db_session,
        project,
        table,
        mapping,
        edge,
        index=1,
    )
    edge.to_entity_id = other_author.id
    db_session.add(edge)
    db_session.commit()
    seed_fresh_network_projection(
        db_session,
        project,
        entities=[fact, author, other_author],
        relationships=[edge],
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert contribution.relationship_id == edge.id
    assert payload["gate_status"] == "fail"
    contribution_integrity = payload["relationships"]["contribution_integrity"]
    assert contribution_integrity["relationship_read_model_mismatch_contributions"] == 1
    assert {
        finding["code"] for finding in payload["findings"] if finding["severity"] == "error"
    } == {"relationship_read_model_mismatch_contributions"}
