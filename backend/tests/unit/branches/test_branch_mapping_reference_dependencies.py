"""A merge may not remove a table or mapping that a surviving mapping still names.

On 10 September 2026 a branch deleted a project's organization table; the
merge purged it and its mapping, and the alumni roster's ``affiliated_with``
relationship kept pointing at both, so every refresh of the roster failed.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.project_branches.branch_checks_global import mapping_reference_check
from backend.modules.project_branches.branch_checks_mapping_references import (
    mapping_reference_dependencies,
)

pytestmark = pytest.mark.integration


def _table(session, project, name: str, *, branch_id=None) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        display_name=name,
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
        source_filename=f"{name}.csv",
    )
    session.add(table)
    session.flush()
    return table


def _mapping(
    session, project, table, name, *, relationships=(), branch_id=None, mapping_id=None, version=1
):
    mapping = TabularOntologyMapping(
        id=mapping_id or uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        datatable_id=table.id,
        version=version,
        status="active",
        name=name,
        schema_fingerprint="schema-v1",
        mapping_config={
            "entity_type": name.lower(),
            "identity_columns": ["id"],
            "aggregation": "row_per_entity",
            "relationship_mappings": list(relationships),
        },
    )
    session.add(mapping)
    session.flush()
    return mapping


@pytest.fixture
def world(db_session, project):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Cleanup")
    db_session.add(branch)
    db_session.flush()
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Remove organizations",
        tree_fingerprint="f" * 64,
        seq=1,
    )
    db_session.add(commit)
    organizations = _table(db_session, project, "Organizations")
    affiliations = _table(db_session, project, "Affiliations")
    roster_table = _table(db_session, project, "Roster")
    organization_mapping = _mapping(db_session, project, organizations, "Organization")
    roster = _mapping(
        db_session,
        project,
        roster_table,
        "Roster",
        relationships=[
            {
                "relationship_type": "affiliated_with",
                "target_mapping_id": str(organization_mapping.id),
                "target_datatable_id": str(organizations.id),
                "join_table_id": str(affiliations.id),
            }
        ],
    )

    def entry(kind, logical, change_type="deleted", *, resource=None):
        db_session.add(
            ProjectBranchCommitEntry(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                commit_id=commit.id,
                resource_kind=kind,
                resource_id=resource or logical,
                logical_resource_id=logical,
                display_name="Changed",
                change_type=change_type,
                fingerprint="f" * 64,
                details={},
            )
        )
        db_session.flush()

    return {
        "branch": branch,
        "commit": commit,
        "organizations": organizations,
        "affiliations": affiliations,
        "roster_table": roster_table,
        "roster": roster,
        "entry": entry,
    }


def test_deleting_a_table_a_surviving_mapping_targets_blocks_the_merge(db_session, world):
    world["entry"]("datatable", world["organizations"].id)

    count, examples = mapping_reference_dependencies(db_session, world["branch"], world["commit"])

    # The table goes, and the mapping built on it goes with it.
    assert count == 2
    assert examples == [
        "Roster: relationship 0 target_datatable_id names a table this branch deletes",
        "Roster: relationship 0 targets a mapping this branch removes",
    ]
    check = mapping_reference_check(count, examples)
    assert check["name"] == "mapping_reference_dependencies"
    assert check["status"] == "failed"


def test_deleting_the_join_table_blocks_the_merge(db_session, world):
    world["entry"]("datatable", world["affiliations"].id)

    count, examples = mapping_reference_dependencies(db_session, world["branch"], world["commit"])

    assert count == 1
    assert examples == ["Roster: relationship 0 join_table_id names a table this branch deletes"]


def test_committing_the_edit_that_drops_the_relationship_clears_it(db_session, project, world):
    world["entry"]("datatable", world["organizations"].id)
    with selected_branch_scope(world["branch"].id):
        edited = _mapping(
            db_session,
            project,
            world["roster_table"],
            "Roster",
            branch_id=world["branch"].id,
        )
    world["entry"]("tabular_ontology_mapping", world["roster"].id, "updated", resource=edited.id)

    assert mapping_reference_dependencies(db_session, world["branch"], world["commit"]) == (0, [])


def test_a_branch_that_deletes_nothing_referenced_passes(db_session, project, world):
    unrelated = _table(db_session, project, "Scratch")
    world["entry"]("datatable", unrelated.id)

    assert mapping_reference_dependencies(db_session, world["branch"], world["commit"]) == (0, [])
    assert mapping_reference_dependencies(db_session, world["branch"], None) == (0, [])


def test_a_removed_target_whose_lineage_moved_to_a_surviving_mapping_passes(
    db_session, project, world
):
    # A model upgrade mapped the organizations onto a new table and declared
    # that it replaces the old mapping; the branch then deletes the old table.
    upgraded = _table(db_session, project, "Organizations v2")
    old_mapping_id = uuid.UUID(
        world["roster"].mapping_config["relationship_mappings"][0]["target_mapping_id"]
    )
    replacement = _mapping(db_session, project, upgraded, "Organization")
    replacement.mapping_config = {
        **replacement.mapping_config,
        "replaces_mapping_id": str(old_mapping_id),
    }
    db_session.add(replacement)
    db_session.flush()
    world["entry"]("datatable", world["organizations"].id)

    # The roster's reference resolves to the replacement after the merge, and
    # its stored table id is not read while the mapping reference resolves.
    assert mapping_reference_dependencies(db_session, world["branch"], world["commit"]) == (0, [])


def test_a_removed_target_with_only_removed_successors_still_blocks(db_session, project, world):
    old_mapping_id = uuid.UUID(
        world["roster"].mapping_config["relationship_mappings"][0]["target_mapping_id"]
    )
    successor = _mapping(db_session, project, world["organizations"], "Organization", version=2)
    successor.mapping_config = {
        **successor.mapping_config,
        "replaces_mapping_id": str(old_mapping_id),
    }
    db_session.add(successor)
    db_session.flush()
    # The successor lives on the deleted table too, so it goes with it.
    world["entry"]("datatable", world["organizations"].id)

    count, examples = mapping_reference_dependencies(db_session, world["branch"], world["commit"])

    assert count == 2
    assert "Roster: relationship 0 targets a mapping this branch removes" in examples
