"""The DB configuration guard follows actual layered Main ownership for table rules."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_resources import promote_change
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.data_access import access_fixture as access_fixture


def test_row_rule_tracks_actual_copy_merged_table_ownership(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        project = session.get(Project, f.project)
        branch = create_branch(session, project, "Reviewed table branch")
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch.id,
            display_name="Promoted table",
            pg_table_name=f"promoted_{uuid.uuid4().hex}",
        )
        with selected_branch_scope(branch.id):
            session.add(table)
            session.commit()
            table_id = table.id
        definition = {
            "kind": "classification",
            "target": "table_rows",
            "table_id": str(table_id),
            "selector": {"asset_kinds": ["datatable"]},
            "scopes": [
                {
                    "dimension_id": str(f.dimension),
                    "values": {"source": "constant", "values": ["first"]},
                }
            ],
        }
        insert = text(
            "INSERT INTO access_rules(project_id,tenant_id,kind,name,definition) "
            "VALUES(:p,:t,'classification','Promoted table rows',"
            "CAST(:definition AS jsonb)) RETURNING id"
        )
        values = {"p": f.project, "t": f.tenant, "definition": json.dumps(definition)}
        with pytest.raises(DBAPIError, match="row rule table belongs"), session.begin_nested():
            session.execute(insert, values)
        join_main(session, project, branch)
        session.commit()
        # DataTable is copy-merged: graph membership alone cannot promote it.
        with pytest.raises(DBAPIError, match="row rule table belongs"), session.begin_nested():
            session.execute(insert, values)
        session.info["allow_project_branch_promotion"] = True
        try:
            with selected_branch_scope(branch.id):
                promote_change(
                    session,
                    branch,
                    MergeCommitEntry(
                        id=uuid.uuid4(),
                        resource_kind="datatable",
                        resource_id=table_id,
                        logical_resource_id=table_id,
                        display_name="Promoted table",
                        change_type="created",
                        fingerprint="fixture",
                    ),
                )
                session.commit()
        finally:
            session.info.pop("allow_project_branch_promotion", None)
        identifier = session.scalar(insert, values)
        session.commit()
        assert identifier is not None
        assert session.get(DataTable, table_id).project_branch_id is None
