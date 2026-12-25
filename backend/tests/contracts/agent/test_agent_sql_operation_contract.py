"""Agent SQL discloses only what the ``agent`` operation admits.

Every row the agent SQL tools return goes into a model prompt, which is the
``agent`` operation, not a plain read. A record, field or table can be readable
by the person and still be withheld from their agent. Row-level security only
answers for reads, so the SQL catalog, the DataTable reader and the ontology
views must each apply the agent requirements themselves.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.contracts.agent.test_access_role_boundaries import _caller
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.project_sql_graph import graph_fixture
from backend.tests.support.protected_values import protect_property

pytestmark = pytest.mark.contract

_AGENT_READER = [
    "project.read",
    "ontology.data.read",
    "asset.read.metadata",
    "asset.read.content",
    "agent.use",
    "agent.tool.read",
    "operation.run.read",
]


def _hold_for_agent(session: Session, project: Project, kind: str, target: uuid.UUID) -> None:
    """Withhold one readable record from agents only.

    This is the state an agent-only classification rule leaves on a matching
    record until the governance worker applies it
    (``lodge_private.hold_rule_access_record``): reads stay open, the agent
    operation is refused, and no access tuple exists yet, so the person still
    sees every tuple of the project.
    """
    with owner_role(session):
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds"
                "(project_id,target_kind,target_id,rule_id,operations) "
                "VALUES (:project,:kind,"
                "lodge_private.logical_access_target(:project,:kind,:target),"
                ":rule,ARRAY['agent'])"
            ),
            {"project": project.id, "kind": kind, "target": target, "rule": uuid.uuid4()},
        )


def _table(session: Session, project: Project, name: str, values: list[str]) -> DataTable:
    return create_table_from_dataframe(
        session,
        project.id,
        name,
        pd.DataFrame({"id": list(range(1, len(values) + 1)), "note": values}),
        source_filename=f"{name}.csv",
    )


def _sql_tool(session_factory, project: Project, caller: AuthUser) -> QueryProjectSqlTool:
    return QueryProjectSqlTool(
        session_factory, project.id, [], user_id=uuid.UUID(caller.user_id), auth_user=caller
    )


def test_agent_withheld_table_is_absent_from_catalog_and_refused(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    native_storage,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        withheld = _table(db_session, project, "Clinical notes", ["diagnosis-secret"])
        allowed = _table(db_session, project, "Visits", ["routine"])
    _hold_for_agent(db_session, project, "datatable", withheld.id)
    db_session.commit()
    tool = _sql_tool(session_factory, project, caller)

    catalog = tool._execute_sync({"action": "catalog", "scope": "tables"})
    assert "error" not in catalog, catalog
    names = {row["name"] for row in catalog["rows"]}
    assert allowed.pg_table_name in names
    assert withheld.pg_table_name not in names
    assert str(withheld.id) not in str(catalog)

    refused = tool._execute_sync(
        {"action": "sql", "sql": f"SELECT * FROM {withheld.pg_table_name}"}
    )
    assert "error" in refused
    assert "diagnosis-secret" not in str(refused)

    rows = tool._execute_sync({"action": "sql", "sql": f"SELECT note FROM {allowed.pg_table_name}"})
    assert rows.get("rows") == [{"note": "routine"}], rows
    count = tool._execute_sync(
        {"action": "sql", "sql": f"SELECT count(*) AS n FROM {allowed.pg_table_name}"}
    )
    assert count.get("rows") == [{"n": 1}], count


def test_exec_project_sql_refuses_an_agent_withheld_table(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    native_storage,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        withheld = _table(db_session, project, "Clinical notes", ["diagnosis-secret"])
        allowed = _table(db_session, project, "Visits", ["routine"])
    _hold_for_agent(db_session, project, "datatable", withheld.id)
    db_session.commit()
    tool = ExecProjectSqlTool(session_factory, project.id, [], user_id=normal_user.id)

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal(caller.principal_kind, caller.user_id)),
    ):
        refused = tool._execute_sync({"sql": f"SELECT * FROM {withheld.pg_table_name}"})
        rows = tool._execute_sync({"sql": f"SELECT note FROM {allowed.pg_table_name}"})
        description = tool.schema()["description"]
    assert "error" in refused
    assert "diagnosis-secret" not in str(refused)
    assert rows.get("rows") == [{"note": "routine"}], rows
    assert withheld.pg_table_name not in description
    assert allowed.pg_table_name in description


def test_agent_withheld_entity_is_absent_from_ontology_and_graph_sql(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    graph_fixture(db_session, project)
    with tenant_scope(project.tenant_id):
        withheld = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="Drug",
            canonical_name="Withheld patient",
            properties={"diagnosis": "withheld-diagnosis"},
        )
        db_session.add(withheld)
        db_session.flush()
        withheld_id = withheld.id
    _hold_for_agent(db_session, project, "entity", withheld_id)
    db_session.commit()
    tool = _sql_tool(session_factory, project, caller)

    entities = tool._execute_sync(
        {"action": "sql", "sql": "SELECT entity_id, label, properties FROM ontology_entities"}
    )
    assert "error" not in entities, entities
    assert entities["rows"], "agent-admitted entities stay queryable"
    assert "Withheld patient" not in str(entities)
    assert "withheld-diagnosis" not in str(entities)
    assert str(withheld_id) not in str(entities)

    catalog = tool._execute_sync({"action": "catalog", "scope": "graph"})
    counts = {row["name"]: row["row_count"] for row in catalog["rows"]}
    assert counts["ontology_entities"] == len(entities["rows"])


def test_agent_withheld_property_is_stripped_from_ontology_views(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """The views withhold agent-denied fields from a person who may read them.

    The SQL tool also refuses callers who do not see every project tuple; the
    view must not depend on that gate to keep a withheld value out of a prompt.
    """
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        patient = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Patient",
            properties={"diagnosis": "agent-withheld-diagnosis", "ward": "east"},
        )
        db_session.add(patient)
        db_session.flush()
        patient_id = patient.id
    defined = define_dimension(db_session, project, "team", ["clinical", "agents"])
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "clinical")
    restrict_operation(
        db_session, defined, "entity", patient_id, "agent", "agents", property_name="diagnosis"
    )
    db_session.commit()
    tool = _sql_tool(session_factory, project, caller)

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        readable = db_session.execute(
            text("SELECT properties->>'diagnosis' FROM entities WHERE id=:id"), {"id": patient_id}
        ).scalar_one()
        assert readable == "agent-withheld-diagnosis", "the person may read the value"
        tool._create_entity_temp_views(db_session)
        try:
            properties = db_session.execute(
                text("SELECT properties FROM pg_temp.ontology_entities WHERE entity_id=:id"),
                {"id": patient_id},
            ).scalar_one()
        finally:
            tool._drop_entity_temp_views(db_session)
    assert properties == {"ward": "east"}


def test_read_restricted_property_stays_queryable_for_a_cleared_caller(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        patient = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Patient",
            properties={"diagnosis": "cleared-diagnosis", "ward": "east"},
        )
        db_session.add(patient)
        db_session.flush()
        patient_id = patient.id
    defined = define_dimension(db_session, project, "team", ["clinical"])
    protect_property(db_session, defined, patient_id, "diagnosis", "clinical")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "clinical")
    db_session.commit()
    tool = _sql_tool(session_factory, project, caller)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": "SELECT properties->>'diagnosis' AS diagnosis, properties->>'ward' AS ward "
            "FROM ontology_entities WHERE label = 'Patient'",
        }
    )
    assert result.get("rows") == [{"diagnosis": "cleared-diagnosis", "ward": "east"}], result


def test_agent_withheld_table_is_refused_on_a_historical_checkout(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    from backend.tests.core.agent.test_sql_exec_branch_overrides import (
        _checkout_user_to_old_txn,
        _seed_two_versions,
    )

    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        table, old, new = _seed_two_versions(
            db_session,
            project,
            name="Clinical history",
            first=pd.DataFrame({"note": ["historical-secret"]}),
            second=pd.DataFrame({"note": ["current"]}),
        )
        _checkout_user_to_old_txn(
            db_session, user=normal_user, table=table, head_txn_id=new, pinned_txn_id=old
        )
    tool = _sql_tool(session_factory, project, caller)
    sql = {"action": "sql", "sql": f"SELECT note FROM {table.pg_table_name}"}
    assert tool._execute_sync(sql).get("rows") == [{"note": "historical-secret"}]

    _hold_for_agent(db_session, project, "datatable", table.id)
    db_session.commit()
    refused = tool._execute_sync(sql)
    assert "error" in refused
    assert "historical-secret" not in str(refused)


def _visible_table(session: Session, project: Project, user: User, table_id: uuid.UUID) -> bool:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id))),
    ):
        return (
            session.execute(
                text("SELECT count(*) FROM data_tables WHERE id=:id"), {"id": table_id}
            ).scalar_one()
            == 1
        )


def test_saved_sql_table_carries_its_sources_requirements(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    native_storage,
) -> None:
    from backend.tests.support.http_fixtures import _create_user

    cleared = _caller(db_session, project, normal_user, [*_AGENT_READER, "asset.write.content"])
    other = _create_user(db_session, email="uncleared@test.local", is_admin=False)
    _caller(db_session, project, other, _AGENT_READER)
    with tenant_scope(project.tenant_id):
        source = _table(db_session, project, "Clinical notes", ["diagnosis-secret"])
        source_id, source_name = source.id, source.pg_table_name
    defined = define_dimension(db_session, project, "team", ["clinical"])
    restrict_record(db_session, defined, "data_tables", source_id, "clinical")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "clinical")
    db_session.commit()
    assert not _visible_table(db_session, project, other, source_id)

    tool = ExecProjectSqlTool(session_factory, project.id, [], user_id=normal_user.id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal(cleared.principal_kind, cleared.user_id)),
    ):
        saved = tool._execute_sync(
            {
                "sql": f"SELECT upper(note) AS shouted FROM {source_name}",
                "save_as": "Derived notes",
            }
        )
    assert saved.get("render_hint") == "table_created", saved
    saved_id = uuid.UUID(saved["table_id"])
    db_session.commit()

    assert _visible_table(db_session, project, normal_user, saved_id)
    assert not _visible_table(db_session, project, other, saved_id)


def test_agent_withheld_neighbour_does_not_shape_visible_graph_metrics(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    from backend.core.network.projections import network_graph_signature
    from backend.core.network.projections.inputs_watermark import (
        INPUTS_AS_OF_KEY,
        read_inputs_watermark,
    )
    from backend.models.base import utcnow
    from backend.models.knowledge.entities import EntityRelationship
    from backend.models.workspaces.network_graph_projections import (
        NetworkGraphProjectionEdge,
        NetworkGraphProjectionNode,
    )

    caller = _caller(db_session, project, normal_user, _AGENT_READER)
    projection = graph_fixture(db_session, project)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        hub = db_session.execute(
            text("SELECT id FROM entities WHERE project_id=:p AND canonical_name='Semaglutide'"),
            {"p": project.id},
        ).scalar_one()
        neighbour = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="Outcome",
            canonical_name="Withheld neighbour",
        )
        db_session.add(neighbour)
        db_session.flush()
        neighbour_id = neighbour.id
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=hub,
            to_entity_id=neighbour_id,
            relationship_type="TREATS",
        )
        db_session.add(edge)
        db_session.flush()
        db_session.add(
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=neighbour_id,
                x=2,
                y=2,
                degree=1,
                pagerank=0.1,
                betweenness=0,
                community=1,
                lod_rank=3,
            )
        )
        db_session.add(
            NetworkGraphProjectionEdge(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                relationship_id=edge.id,
                from_entity_id=hub,
                to_entity_id=neighbour_id,
                relationship_type="TREATS",
                lod_rank=2,
                source_community=1,
                target_community=1,
                intra_community=True,
            )
        )
        db_session.flush()
        projection.graph_signature = network_graph_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        projection.metadata_json = {
            **(projection.metadata_json or {}),
            INPUTS_AS_OF_KEY: read_inputs_watermark().isoformat(),
        }
        projection.updated_at = utcnow()
        db_session.add(projection)
        db_session.commit()
    tool = _sql_tool(session_factory, project, caller)
    sql = {"action": "sql", "sql": "SELECT label, degree FROM graph_nodes ORDER BY label"}

    visible = tool._execute_sync(sql)
    assert "error" not in visible, visible
    degrees = {row["label"]: row["degree"] for row in visible["rows"]}
    assert degrees["Semaglutide"] == 2, "the neighbour counts while the agent may use it"

    _hold_for_agent(db_session, project, "entity", neighbour_id)
    db_session.commit()
    withheld = tool._execute_sync(sql)
    assert "error" not in withheld, withheld
    degrees = {row["label"]: row["degree"] for row in withheld["rows"]}
    assert "Withheld neighbour" not in degrees
    assert degrees["Semaglutide"] != 2
    assert degrees["Semaglutide"] is None
    assert withheld.get("notes"), withheld
