"""Rule 7 after the fact: a link and its evidence hide when its foreign endpoint does.

The edge's own access tuple is combined from its endpoints when it is written. A
restriction the owning project puts on the target entity later must still hide the
link, and every child record that follows it, from a reader who cannot see the
target, while the linking project's own run record stays readable. A writer who
cannot read the columns the targets are matched on cannot save the mapping.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.transactions import commit_snapshot
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_project_read_access import _define_scope
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_cross_project_tabular_targets import (
    _approve,
    _player_config,
    _run,
    _team_config,
)
from backend.tests.support.cross_project_world import add_project
from backend.tests.support.database_fixtures import (
    FIXTURE_READER,
    _route_control_sessions_to_test_factory,
    ensure_fixture_reader,
)

pytestmark = pytest.mark.integration

_EVIDENCE_SQL = text(
    "SELECT id FROM ontology_relationship_contributions WHERE relationship_id = :edge "
    "UNION ALL SELECT assertion_id FROM tabular_relationship_assertions "
    "WHERE relationship_id = :edge "
    "UNION ALL SELECT id FROM entity_tabular_contributions WHERE relationship_id = :edge"
)
_EDGE_TUPLE_SQL = text("SELECT access_tuple_id FROM entity_relationships WHERE id = :id")
_PROPAGATION = "lodge_propagate_record_access"


@pytest.fixture
def db_session(engine, owner_engine, monkeypatch):
    """Commit the materialized graph so a separate governed reader can inspect it."""
    from backend.core.db import session as db_session_module

    ensure_fixture_reader(owner_engine)
    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    _route_control_sessions_to_test_factory(monkeypatch)
    with principal_scope(FIXTURE_READER), Session(engine) as session:
        yield session
    _delete_committed_world(owner_engine)


def _delete_committed_world(owner_engine) -> None:
    """Remove what this file committed, so later tests can create their fixtures again.

    The linking project goes first: its links hold the owning project, which
    refuses deletion while another project links into it. Append-only records
    (domain events) still name the user, so the user stays under a retired email
    and the next ``admin_user`` fixture can take the address again.
    """

    with owner_engine.begin() as connection:
        users = list(
            connection.execute(
                text("SELECT id FROM users WHERE email = 'admin@test.local'")
            ).scalars()
        )
        projects = connection.execute(
            text(
                "SELECT id FROM projects WHERE owner_id = ANY(CAST(:users AS uuid[])) "
                "ORDER BY (name = 'League owner'), id"
            ),
            {"users": users},
        ).scalars()
        for project_id in list(projects):
            connection.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
        connection.execute(
            text(
                "UPDATE users SET email = 'retired-' || id::text || '@test.local' "
                "WHERE id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": users},
        )


@pytest.fixture
def linked(db_session: Session, owner_engine, project, monkeypatch):
    """Project ``project`` links its players to teams that another project owns."""
    from backend.config import settings

    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    owner = add_project(db_session, project.owner_id, "League owner")
    db_session.commit()
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=owner.id, entity_types=["team"]
    )
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["player"],
        relationship_types=[("plays_for", "player", "team")],
    )
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_type_project_id=owner.id)
    )
    db_session.commit()
    teams = _datatable(
        db_session,
        owner,
        name="Teams",
        columns=_columns("team_id", "team_name"),
        pk_columns=["team_id"],
    )
    players = _datatable(
        db_session,
        project,
        name="Players",
        columns=_columns("player_id", "player_name", "team_id"),
        pk_columns=["player_id"],
    )
    inputs = {
        teams.id: [{"team_id": "t1", "team_name": "Badgers"}],
        players.id: [{"player_id": "p1", "player_name": "Ana", "team_id": "t1"}],
    }
    with Session(owner_engine) as writer:
        for table_id, rows in inputs.items():
            table = writer.get(DataTable, table_id)
            commit_snapshot(
                writer,
                datatable_id=table_id,
                df=pd.DataFrame(rows),
                schema_snapshot=table.columns,
                idempotency_key=f"endpoint-visibility-{table_id}",
            )
            writer.commit()
    db_session.expire_all()
    team_mapping = _approve(db_session, owner, teams, _team_config(teams))
    assert _run(db_session, owner, team_mapping, teams).status == "completed"
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))
    run = _run(db_session, project, mapping, players)
    assert run.status == "completed", run.failures
    db_session.commit()
    return SimpleNamespace(
        owner=owner, teams=teams, players=players, team_mapping=team_mapping, run_id=run.id
    )


def _observed(engine, project, edge_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, bool]:
    principal = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(principal), Session(engine) as reader:
        return {
            "edge": reader.get(EntityRelationship, edge_id) is not None,
            "evidence": bool(reader.execute(_EVIDENCE_SQL, {"edge": edge_id}).all()),
            "run": reader.get(TabularOntologyMaterializationRun, run_id) is not None,
        }


def test_restricting_the_foreign_target_hides_the_link_and_its_evidence_and_clearance(
    db_session: Session, engine, owner_engine, project, linked
) -> None:
    edge = db_session.scalars(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).one()
    edge_id, target_id = edge.id, edge.to_entity_id
    assert edge.to_entity_project_id == linked.owner.id
    assert _observed(engine, project, edge_id, linked.run_id) == {
        "edge": True,
        "evidence": True,
        "run": True,
    }

    # The owner restricts the team to a key nobody holds. Write-time propagation
    # would also recombine the edge's tuple; it is held off for this one update so
    # the edge row and its evidence stay exactly as written, and only the read-time
    # endpoint check (rule 7) can hide them.
    dimension, keys = _define_scope(
        owner_engine,
        SimpleNamespace(tenant=project.tenant_id, project_a=linked.owner.id),
        "restricted",
    )
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            linked.owner.id,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["restricted"]}))})
            ),
        )
        edge_tuple = session.execute(_EDGE_TUPLE_SQL, {"id": edge_id}).scalar_one()
        session.execute(text(f"ALTER TABLE entities DISABLE TRIGGER {_PROPAGATION}"))
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": target_id},
        )
        session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        session.execute(text(f"ALTER TABLE entities ENABLE TRIGGER {_PROPAGATION}"))
        session.commit()
        assert session.execute(_EDGE_TUPLE_SQL, {"id": edge_id}).scalar_one() == edge_tuple
    assert _observed(engine, project, edge_id, linked.run_id) == {
        "edge": False,
        "evidence": False,
        "run": True,
    }
    _refuses_targets_matched_on_a_column_the_writer_cannot_read(
        db_session, owner_engine, project, linked
    )


def _refuses_targets_matched_on_a_column_the_writer_cannot_read(
    db_session: Session, owner_engine, project, linked
) -> None:
    """Save-time clearance; runs on the same committed world (its fixtures cannot repeat)."""

    dimension, marking = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:id,:tenant,:project,'marking','identity','Identity')"
            ),
            {"id": dimension, "tenant": project.tenant_id, "project": linked.owner.id},
        )
        connection.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:tenant,:project,:dimension,'restricted','Restricted')"
            ),
            {
                "id": marking,
                "tenant": project.tenant_id,
                "project": linked.owner.id,
                "dimension": dimension,
            },
        )
        connection.execute(
            text(
                "UPDATE data_tables SET columns=(SELECT jsonb_agg(CASE WHEN c->>'name'='team_id' "
                "THEN c || jsonb_build_object('access_markings',"
                "jsonb_build_array(CAST(:mark AS text))) "
                "ELSE c END ORDER BY ordinal) FROM jsonb_array_elements(columns::jsonb) "
                "WITH ORDINALITY AS x(c,ordinal)) WHERE id=:table"
            ),
            {"mark": marking, "table": linked.teams.id},
        )
    principal = AccessPrincipal("user", str(project.owner_id))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(principal),
        Session(db_session.get_bind()) as writer,
    ):
        with pytest.raises(
            MappingValidationError, match="cannot read target column\\(s\\) team_id"
        ):
            require_readable_foreign_targets(
                writer,
                user_or_id=project.owner_id,
                project_id=project.id,
                mapping_config=_player_config(linked.players, linked.owner, linked.team_mapping),
            )
