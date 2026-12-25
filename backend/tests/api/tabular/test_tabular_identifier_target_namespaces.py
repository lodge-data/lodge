"""The namespaces offered for linking a kind by identifier are exactly the ones a save accepts.

A namespace is listed for a kind when it is registered and declared unique for
that kind in the project, by an active mapping or by the kind's resolution
contract. The list is gated like the mapping list.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.tabular_ontology import identifier_targets
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.tests.api.access.test_tabular_mapping_member_read import _auth, _member
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _seed_ontology,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

UNIQUE = "court_metrics_team_id"
SHARED = "conference_code"
UNDECLARED = "arena_code"


def _teams_mapping(session: Session, project: Project, *, status: str = "active") -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="All teams",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "hoops_id", "type": "TEXT"}, {"name": "conf", "type": "TEXT"}],
    )
    session.add(table)
    session.flush()
    session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status=status,
            name="All teams",
            schema_fingerprint="fixture",
            mapping_config={
                "entity_type": "team",
                "identity_columns": ["hoops_id"],
                "property_mappings": [{"property": "conf", "column": "conf", "type": "string"}],
                "identity_resolution": {
                    "identifier_claims": [
                        {"namespace": UNIQUE, "column": "hoops_id", "role": "entity_unique"},
                        {"namespace": SHARED, "column": "conf", "role": "weak_signal"},
                    ]
                },
            },
        )
    )
    session.commit()


@pytest.fixture
def league(db_session: Session, project: Project) -> Project:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "player"],
    )
    for name, label in (
        (UNIQUE, "Court Metrics team ID"),
        (SHARED, "Conference"),
        (UNDECLARED, "Arena"),
    ):
        db_session.add(
            IdentityNamespace(tenant_id=project.tenant_id, name=name, display_name=label)
        )
    db_session.commit()
    _teams_mapping(db_session, project)
    return project


def _list(client: TestClient, project: Project, user: User, entity_type: str):
    return client.get(
        f"/api/projects/{project.id}/ontology/tabular/identifier-target-namespaces",
        params={"entity_type": entity_type},
        headers=_auth(user),
    )


def test_handler_runs_in_the_threadpool() -> None:
    import inspect

    assert not inspect.iscoroutinefunction(identifier_targets.list_identifier_target_namespaces)


def test_lists_only_namespaces_declared_unique_for_the_kind(
    client: TestClient, db_session: Session, league: Project, admin_user: User
) -> None:
    member = _member(db_session, league, admin_user)

    teams = _list(client, league, member, "team")
    players = _list(client, league, member, "player")
    missing = _list(client, league, member, "stadium")

    assert teams.status_code == 200, teams.text
    # A weak signal and a namespace nobody declared are not offered.
    assert teams.json() == [{"name": UNIQUE, "display_name": "Court Metrics team ID"}]
    assert players.json() == []
    assert missing.json() == []


def test_a_retired_mapping_no_longer_declares_its_namespace(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["team"]
    )
    db_session.add(
        IdentityNamespace(tenant_id=project.tenant_id, name=UNIQUE, display_name="Court")
    )
    db_session.commit()
    _teams_mapping(db_session, project, status="retired")
    member = _member(db_session, project, admin_user)

    assert _list(client, project, member, "team").json() == []


def test_a_member_without_schema_read_is_refused_like_the_mapping_list(
    client: TestClient, db_session: Session, league: Project, admin_user: User
) -> None:
    member = _member(db_session, league, admin_user, schema_read=False)

    assert _list(client, league, member, "team").status_code == 404


def test_a_blank_kind_is_rejected(
    client: TestClient, db_session: Session, league: Project, admin_user: User
) -> None:
    member = _member(db_session, league, admin_user)

    assert _list(client, league, member, "").status_code == 422
