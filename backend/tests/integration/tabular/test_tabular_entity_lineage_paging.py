"""Deferred row lineage is checked one bounded page of observed rows at a time."""

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization import entity_lineage
from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
    write_tabular_entity_lineage_from_contributions,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _datatable,
    _mapping,
)

pytestmark = pytest.mark.integration


def test_generation_lineage_is_written_one_bounded_page_at_a_time(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_user: User,
) -> None:
    """No lineage statement reads more than one page of observed rows.

    One statement over a whole large table can outlive the 10-minute
    statement budget on every attempt.
    """

    table = _datatable(db_session, project, name="Paged lineage", columns=[], row_count=5)
    mapping = _mapping(
        db_session, table, entity_type="account", identity_columns=["id"], name_column=None
    )
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        actor_id=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()
    generation = uuid.uuid4()
    for index in range(5):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="account",
            canonical_name=f"Account {index}",
            properties={},
        )
        db_session.add(entity)
        db_session.flush()
        contribution = EntityTabularContribution(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key=f"row-{index}",
            identity_values={"id": index},
        )
        db_session.add(contribution)
        db_session.flush()
        db_session.add(
            TabularMaterializationRunEntity(
                run_id=run.id,
                generation=generation,
                ordinal=10 + index,
                row_key=contribution.row_key,
                entity_id=entity.id,
                contribution_id=contribution.id,
                is_new=True,
                changed=True,
            )
        )
    db_session.flush()
    monkeypatch.setattr(entity_lineage, "LINEAGE_PAGE_ROWS", 2)
    windows: list[tuple[int, int]] = []
    execute = db_session.execute

    def capture(statement, *args, **options):
        if str(statement).lstrip().startswith("WITH selected ("):
            windows.append((args[0]["first_ordinal"], args[0]["end_ordinal"]))
        return execute(statement, *args, **options)

    progress: list[tuple[int, int]] = []
    kwargs = dict(run=run, entity_type="account", emitter=EmitterEnvelope(), generation=generation)
    with monkeypatch.context() as patch:
        patch.setattr(db_session, "execute", capture)
        written = write_tabular_entity_lineage_from_contributions(
            db_session, **kwargs, progress=lambda checked, total: progress.append((checked, total))
        )
    assert written == 5
    assert windows == [(10, 12), (12, 14), (14, 15)]
    assert progress == [(2, 5), (4, 5), (5, 5)]
    edges = db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == table.id)).all()
    assert sorted(edge.locator["row_key"] for edge in edges) == [f"row-{i}" for i in range(5)]
    assert write_tabular_entity_lineage_from_contributions(db_session, **kwargs) == 0
