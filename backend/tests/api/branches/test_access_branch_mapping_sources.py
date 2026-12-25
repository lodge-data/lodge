"""The input-approval picker offers mappings on open branches, and only on request.

An admin approving a branch mapping as a rule input source must be able to
find it, and choose one of the revisions it can read: Main's and its own
branch's, never another branch's. Other pickers keep listing Main only.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.tests.api.access.test_tenant_capability_read_routes import _api, holder
from backend.tests.api.access.test_tenant_capability_read_routes import world as world


def _branch_mapping(
    session: Session, project: Project, status: str = "active"
) -> dict[str, uuid.UUID]:
    """A table, a mapping on a branch, and revisions on Main, that branch and another."""
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Roster",
        pg_table_name=f"roster_{uuid.uuid4().hex}",
    )
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Slack trial",
        status="active",
    )
    other = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Other trial", status="active"
    )
    session.add_all([table, branch, other])
    session.flush()
    ids = {"table": table.id, "branch_id": branch.id}

    def revision(owner: uuid.UUID | None) -> uuid.UUID:
        row = AssetMaterialization(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=owner,
            asset_kind="datatable",
            asset_id=table.id,
            metadata_json={"transaction_id": str(uuid.uuid4())},
        )
        session.add(row)
        session.flush()
        return row.id

    ids["main"] = revision(None)
    with project_branch_scope(branch.id):
        mapping = TabularOntologyMapping(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            name="Branch roster",
            status="active",
            schema_fingerprint="c" * 64,
            mapping_config={},
        )
        session.add(mapping)
        session.flush()
        ids["mapping"] = mapping.id
        ids["branch"] = revision(branch.id)
    with project_branch_scope(other.id):
        ids["other"] = revision(other.id)
    if status == "archived":
        # Archived after it was seeded: an archived branch takes no writes.
        branch.status, branch.archived_at = "archived", utcnow()
    session.commit()
    return ids


def test_input_approval_picker_offers_an_open_branch_mapping_and_its_revisions(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    project = world["project"]
    ids = _branch_mapping(db_session, project)
    person = holder(db_session, world, "access.rules.read")
    base = f"/api/admin/access/projects/{project.id}/sources"

    with_branches = _api(
        client, person, "GET", f"{base}?kind=tabular_ontology_mapping&branches=true"
    )
    main_only = _api(client, person, "GET", f"{base}?kind=tabular_ontology_mapping")
    other_kind = _api(client, person, "GET", f"{base}?kind=document&branches=true")
    revisions = _api(client, person, "GET", f"{base}/{ids['mapping']}/revisions")

    assert with_branches.status_code == 200, with_branches.text
    assert {(row["id"], row["branch_name"]) for row in with_branches.json()["sources"]} == {
        (str(ids["mapping"]), "Slack trial")
    }
    assert main_only.json()["sources"] == []
    assert other_kind.status_code == 400
    assert revisions.status_code == 200, revisions.text
    # Main's revision and the mapping's own branch's, never another branch's.
    assert {row["id"] for row in revisions.json()["revisions"]} == {
        str(ids["main"]),
        str(ids["branch"]),
    }


def test_a_mapping_on_an_archived_branch_is_not_offered(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    project = world["project"]
    ids = _branch_mapping(db_session, project, status="archived")
    person = holder(db_session, world, "access.rules.read")
    base = f"/api/admin/access/projects/{project.id}/sources"

    listed = _api(client, person, "GET", f"{base}?kind=tabular_ontology_mapping&branches=true")
    revisions = _api(client, person, "GET", f"{base}/{ids['mapping']}/revisions")

    assert listed.json()["sources"] == []
    assert revisions.status_code == 404
