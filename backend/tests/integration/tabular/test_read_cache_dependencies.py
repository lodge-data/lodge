"""Every table a computed read touches is versioned, or reviewed as not needing a version."""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.read_cache.versioned_inputs import VERSIONED_TABLES
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, URL, Harness
from backend.tests.integration.tabular.test_read_cache_page import PARAMS, _seed
from backend.tests.support.main_membership import create_branch
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.statements import Statements

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

VERSIONED = {spec.table for spec in VERSIONED_TABLES}

#: Tables a computed read touches that the data version does not need to cover,
#: each with the reason. A table that appears in a read and in neither set fails
#: the test below: someone added a dependency the cache cannot see.
NOT_VERSIONED: dict[str, str] = {
    "projects": (
        "the project's tenant, which is part of the request identity; moving a project "
        "to another tenant re-stamps its versioned rows. Its active-revision pointer is "
        "versioned by a column-guarded trigger (POINTER_TABLES)"
    ),
    "users": "authentication of the caller, repeated on every request before the cache",
    "project_members": "project authorization, resolved on every request before the cache",
    "project_group_members": "project authorization, resolved on every request before the cache",
    "group_members": (
        "project authorization through groups, resolved on every request before the cache"
    ),
    "role_definitions": "project authorization, resolved on every request before the cache",
    "tenants": "tenant status check of the request, repeated on every request",
    "entity_restricted_properties": (
        "protected values; a row exists only under an access tuple, and any access tuple "
        "makes every read of the project caller-dependent"
    ),
    "project_branches": (
        "branch existence and status, checked by the branch middleware. A branch's "
        "active-revision pointer is versioned by a column-guarded trigger (POINTER_TABLES)"
    ),
    "pg_trigger": "the catalog check that the version triggers are installed",
    "read_cache_changes": "the data version itself",
    "data_tables": (
        "summary sources: the fence probe reads them on every request, in the same "
        "statement as the data version (summary_sources.FENCE_COLUMNS_SQL)"
    ),
    "entity_timeseries_observations": (
        "summary sources: the fence probe reads whether direct observations exist on every "
        "request, and their existence disables caching for the request"
    ),
    "entity_timeseries_property_definitions": "summary sources, read by the fence probe",
    "entity_timeseries_source_ref_coverage": "summary sources, read by the fence probe",
    "tabular_ontology_mappings": "summary sources, read by the fence probe",
    "audit_log": "written by the read's audit trail, never read into the response",
}

TABLE = re.compile(
    r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:ONLY\s+)?(?:public\.)?\"?([a-z_][a-z0-9_]*)\"?", re.I
)
WORDS = {
    "mapping",
    "scoped",
    "lateral",
    "cast",
    "select",
    "unnest",
    "generate_series",
    "values",
    "lodge_new_rows",
    # Queries named inside the page statement, not tables.
    "ordered_entity_candidates",
    "ordered_page_cursor",
    "ordered_page_owners",
    "scoped_entities",
    # Both inspect access tuples, whose presence already disables shared responses.
    "lodge_denied_access_operations",
    "lodge_hidden_properties",
}


class Trace(Statements):
    """The tables each statement touched, keyed by table, with the statement verbs."""

    @property
    def tables(self) -> dict[str, set[str]]:
        tables: dict[str, set[str]] = {}
        for statement in self.seen:
            for match in TABLE.finditer(statement):
                name = match.group(1).lower()
                if name not in WORDS:
                    tables.setdefault(name, set()).add(statement.strip().split()[0].upper())
        return tables


def _page(client: TestClient, project: Project, **overrides: Any) -> None:
    params = {"project_id": str(project.id), **PARAMS, **overrides}
    assert client.get("/api/ontology/entities/page", params=params).status_code == 200


def test_a_computed_page_reads_only_versioned_or_reviewed_tables(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    db_session.add(
        EntityGraphRevision(
            project_id=project.id, tenant_id=project.tenant_id, revision_number=1, status="active"
        )
    )
    db_session.flush()
    branch = create_branch(db_session, project, "Draft")
    commit_boundary(db_session)
    engine = db_session.get_bind()

    with Trace(engine) as trace:
        # Each variant reaches different SQL: a summary directory, a projected page ordered
        # and filtered by property values, a text search, a document filter, the world view
        # off, an exact total, a keyset continuation, and a branch read.
        _page(admin_client, project, view="summary", fields=[], order_by=None)
        _page(admin_client, project, order_by="rating:desc", prop=["position:eq:G"])
        _page(admin_client, project, order_by="name", search="Ad")
        _page(admin_client, project, order_by="mention_count:desc", include_total="true")
        _page(admin_client, project, include_all="true", order_by="updated_at")
        _page(admin_client, project, limit=2, order_by="rating:desc")
        admin_client.get(
            "/api/ontology/entities/page",
            params={"project_id": str(project.id), **PARAMS},
            headers={"X-Lodge-Branch-Id": str(branch.id)},
        )

    touched = {name for name, kinds in trace.tables.items() if kinds & {"SELECT", "WITH"}}
    unreviewed = sorted(touched - VERSIONED - set(NOT_VERSIONED))
    assert not unreviewed, (
        "A computed entity page now reads tables the response cache does not version. "
        "Add a trigger (backend/migrations/read_version_triggers.py) or review the table "
        f"in NOT_VERSIONED: {unreviewed}"
    )


def test_a_computed_cohort_page_reads_only_versioned_or_reviewed_tables(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = _seed(db_session, project)["Ada"]
    Harness(monkeypatch, person)
    commit_boundary(db_session)

    with Trace(db_session.get_bind()) as trace:
        response = admin_client.post(URL, params={"project_id": str(project.id)}, json=BODY)

    assert response.status_code == 200
    touched = {name for name, kinds in trace.tables.items() if kinds & {"SELECT", "WITH"}}
    unreviewed = sorted(touched - VERSIONED - set(NOT_VERSIONED))
    assert not unreviewed, f"unreviewed tables read by a computed cohort page: {unreviewed}"


def test_every_reviewed_exemption_names_a_table_that_exists(db_session: Session) -> None:
    existing = {
        row[0]
        for row in db_session.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
    }
    # pg_trigger is a system catalog, not a public table.
    assert not sorted(set(NOT_VERSIONED) - existing - {"pg_trigger"}), "stale exemptions"
    assert VERSIONED <= existing
