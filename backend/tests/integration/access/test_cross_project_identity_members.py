"""Identity membership requires both resolver evidence and a declared identity type."""

from sqlalchemy import text
from sqlmodel import select

from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.cross_project_resolution.members import neighboring_records
from backend.tests.integration.ontology.test_cross_project_resolution import LINK, _execute, _run
from backend.tests.integration.ontology.test_cross_project_resolution import pair as pair
from backend.tests.support.cross_project_world import add_entity


def test_identity_members_are_visible_in_both_directions_and_revocable(
    db_session, pair, session_factory
):
    first = _execute(db_session, _run(db_session, pair), session_factory)
    assert first.status == "completed", first.error_text
    tenant = pair.project.tenant_id
    source, target = pair.io["Ana Ruiz"].id, pair.roster["Ana Ruiz"].id
    assert neighboring_records(db_session, {source}, tenant) == []
    declaration = db_session.exec(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.name == LINK,
            RelationshipTypeDefinition.project_id == pair.project.id,
        )
    ).one()
    declaration.identifies_same_entity = True
    db_session.add(declaration)
    db_session.flush()
    forward = neighboring_records(db_session, {source}, tenant)
    assert [(row.from_entity_id, row.to_entity_id) for row in forward] == [(source, target)]
    assert neighboring_records(db_session, {target}, tenant) == forward
    db_session.execute(
        text("UPDATE entity_resolution_decisions SET protected=false WHERE source_entity_id=:id"),
        {"id": source},
    )
    assert neighboring_records(db_session, {source}, tenant) == []


def test_sync_rechecks_both_projects_and_leaves_unchanged_inputs_alone(
    db_session, pair, session_factory
):
    from backend.models.base import utcnow
    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyMaterializationRun,
    )
    from backend.modules.ontology.cross_project_resolution.sync import request_identity_syncs
    from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
        _datatable,
    )

    declaration = db_session.exec(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.name == LINK,
            RelationshipTypeDefinition.project_id == pair.project.id,
        )
    ).one()
    declaration.identifies_same_entity = True
    declaration.created_by = pair.project.owner_id
    db_session.add(declaration)
    db_session.commit()

    def finish(expected_links):
        (run_id,) = request_identity_syncs(db_session)
        run = _execute(db_session, db_session.get(EntityResolutionRun, run_id), session_factory)
        assert run.status == "completed", run.error_text
        assert run.counts["links_created"] == expected_links, run.counts
        assert request_identity_syncs(db_session) == []

    finish(2)
    for project in (pair.project, pair.hub):
        add_entity(db_session, project, "Sam Rivers", "person")
        table = _datatable(db_session, project, name="Directory", columns=[])
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            name="Directory",
            schema_fingerprint="f",
            mapping_config={"entity_type": "person"},
        )
        db_session.add(mapping)
        db_session.flush()
        db_session.add(
            TabularOntologyMaterializationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                schema_fingerprint="f",
                status="completed",
                completed_at=utcnow(),
            )
        )
        db_session.commit()
        finish(1 if project.id == pair.hub.id else 0)


def test_sync_skips_a_refresh_that_re_materializes_the_same_source_content(
    db_session, pair, session_factory
):
    import uuid

    from backend.models.base import utcnow
    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyMaterializationRun,
    )
    from backend.models.tables.tabular_ontology_schemas import UNCHANGED_INPUT_OF_OPTION
    from backend.models.tables.transactions import DataTableTransaction
    from backend.modules.ontology.cross_project_resolution.sync import request_identity_syncs
    from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
        _datatable,
    )

    declaration = db_session.exec(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.name == LINK,
            RelationshipTypeDefinition.project_id == pair.project.id,
        )
    ).one()
    declaration.identifies_same_entity = True
    declaration.created_by = pair.project.owner_id
    db_session.add(declaration)
    db_session.commit()

    def settle() -> int:
        queued = request_identity_syncs(db_session)
        for run_id in queued:
            run = _execute(db_session, db_session.get(EntityResolutionRun, run_id), session_factory)
            assert run.status == "completed", run.error_text
        return len(queued)

    assert settle() == 1
    project = pair.hub
    table = _datatable(db_session, project, name="Roster", columns=[])
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Roster",
        schema_fingerprint="f",
        mapping_config={"entity_type": "person"},
    )
    db_session.add(mapping)
    db_session.commit()

    def commit_snapshot() -> uuid.UUID:
        transaction = DataTableTransaction(
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            transaction_type="snapshot",
            parquet_object_key=f"tables/{uuid.uuid4()}.parquet",
            committed_at=utcnow(),
            idempotency_key=uuid.uuid4().hex,
        )
        db_session.add(transaction)
        db_session.commit()
        return transaction.id

    def materialize(transaction_id: uuid.UUID | None, **options) -> uuid.UUID:
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=transaction_id,
            schema_fingerprint="f",
            status="completed",
            completed_at=utcnow(),
            execution_options=options,
        )
        db_session.add(run)
        db_session.commit()
        return run.id

    first = commit_snapshot()
    loaded = materialize(first)
    assert settle() == 1
    # The same transaction again: nothing about the rows changed.
    materialize(first)
    assert settle() == 0
    # A load that kept the earlier load's output, recorded without a transaction.
    materialize(
        None,
        **{UNCHANGED_INPUT_OF_OPTION: {"run_id": str(loaded), "source_transaction_id": str(first)}},
    )
    assert settle() == 0
    materialize(commit_snapshot())
    assert settle() == 1
