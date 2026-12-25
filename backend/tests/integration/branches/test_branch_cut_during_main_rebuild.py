"""A branch cut while Main's links are being rebuilt still merges.

A project's first build is followed within seconds by an event-triggered
rebuild of the same mappings. A user who branches in between and edits a
record forks the record and its links onto the branch at their pre-rebuild
state. The rebuild then rewrites those Main links with the same content and a
new run stamp. Check & merge must not refuse the branch for that.

Unlike ``test_layered_merge_run_provenance``, which re-stamps rows by hand, this
drives the real tabular materializer, so it also pins down what a rebuild
actually writes to a link.
"""
# ruff: noqa: F811

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.tabular_mapping.materialization import input_plan, selected_source
from backend.modules.project_branches.copy_on_write import record_working_copy_change
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    merge,
    new_branch,
)
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.relationship_row_mode_support import _custom_mapping
from backend.tests.integration.branches.test_layered_merge_run_provenance import _check
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _seed_relationship_type,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


def _row(key: int, region: str) -> dict[str, str]:
    return {
        "account_id": f"acct-{key}",
        "account_name": f"Account {key}",
        "region": region,
        "tier": "1",
    }


@pytest.fixture
def built(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger,
    native_scratch_for_small_tests: None,
):
    """Main after the first build: accounts linked to their regions."""

    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier")
    table.pk_columns = ["account_id"]
    db_session.add(table)
    _seed_entity_type(db_session, project, "account")
    _seed_entity_type(db_session, project, "region")
    _seed_relationship_type(
        db_session, project, name="in_region", from_entity_type="account", to_entity_type="region"
    )
    regions = _datatable(
        db_session,
        project,
        name="Regions",
        columns=_columns("region"),
        pk_columns=["region"],
        row_count=2,
    )
    region_mapping = _custom_mapping(
        db_session,
        regions,
        {
            "entity_type": "region",
            "identity_columns": ["region"],
            "name_column": "region",
            "property_mappings": [],
            "relationship_mappings": [],
            "property_provenance_mode": "row",
            "schema_fingerprint": tabular_mapping.schema_fingerprint(regions),
        },
    )
    rows = [_row(1, "NA"), _row(2, "EU")]
    source = fake_arrow_open_row_stream_by_table(
        {table.id: rows, regions.id: [{"region": "NA"}, {"region": "EU"}]}
    )
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    account_mapping = _mapping(db_session, table, property_provenance_mode="row")
    account_mapping.mapping_config = {
        **account_mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "in_region",
                "source_columns": ["region"],
                "target_mapping_id": str(region_mapping.id),
                "target_identity_columns": ["region"],
                "target_entity_type": "region",
            }
        ],
    }
    db_session.add(account_mapping)
    db_session.commit()
    commit("snapshot", rows)
    db_session.commit()
    _run(db_session, region_mapping, regions, project)
    _run(db_session, account_mapping, table, project)
    # The rebuild order the starter's event trigger follows: targets first.
    return [(region_mapping, regions), (account_mapping, table)]


def _main_account(session: Session, project: Project, name: str) -> Entity:
    return session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == name)
        .where(col(Entity.project_branch_id).is_(None))
    ).one()


def _main_links(session: Session, entity: Entity) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in session.execute(
            text(
                "SELECT * FROM entity_relationships WHERE project_branch_id IS NULL "
                "AND (from_entity_id = :id OR to_entity_id = :id) ORDER BY id"
            ),
            {"id": entity.id},
        ).mappings()
    ]


def _edit_on_branch(session: Session, branch_id: uuid.UUID, entity: Entity) -> None:
    """What PATCH /entities/{id}/profile does on a branch: fork the record and its links."""

    with project_branch_scope(branch_id):
        working = ensure_branch_entity(session, entity)
        working.properties = {**(working.properties or {}), "owner": "Theo Park"}
        session.add(working)
        record_working_copy_change(
            session, working, resource_kind="entity", display_name=working.canonical_name
        )
        session.commit()


def test_a_branch_cut_before_mains_link_rebuild_merges(
    db_session: Session, project: Project, built: list[tuple[Any, Any]]
) -> None:
    account = _main_account(db_session, project, "Account 1")
    links_before = _main_links(db_session, account)
    assert links_before, "the first build linked the account to its region"
    branch = new_branch(db_session, project)
    _edit_on_branch(db_session, branch.id, account)

    for mapping, table in built:
        _run(db_session, mapping, table, project, force=True)
    links_after = _main_links(db_session, account)
    moved = {
        key
        for before, after in zip(links_before, links_after, strict=True)
        for key in before
        if before[key] != after[key]
    }
    # The rebuild wrote the same links and only re-stamped them.
    assert moved == {"projection_run_id", "updated_at"}

    commit_everything(db_session, branch)
    report = merge(db_session, branch)

    diverged = _check(report, "main_has_not_diverged")
    assert diverged is None or diverged["status"] == "passed", diverged
    db_session.expire_all()
    merged = db_session.get(Entity, account.id)
    assert merged is not None and merged.project_branch_id is None
    assert (merged.properties or {}).get("owner") == "Theo Park"
    merged_links = {
        link.id: link.projection_run_id
        for link in db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.from_entity_id) == account.id)
        ).all()
    }
    # Main keeps the rebuild's stamp: the branch never re-stamped its links.
    assert merged_links == {link["id"]: link["projection_run_id"] for link in links_after}
