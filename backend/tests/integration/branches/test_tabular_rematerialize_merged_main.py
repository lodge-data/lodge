"""Re-ingesting on Main matches the entities a merged branch brought to Main.

After the layered merge (docs/architecture/project-branch-layered-main.md) a merged branch's
entities, contributions and claims keep ``project_branch_id = <branch>`` and
count as Main's through ``project_main_members``. Ingest that looked for its
prior output by ``project_branch_id IS NULL`` (or compared labels in Python)
missed them: a returning row created a second entity beside its archived Main
twin, and every unchanged row wrote a second contribution beside its merged one.
"""

# ruff: noqa: F403,F405
from __future__ import annotations

from sqlalchemy import text

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.unit.branches.test_main_membership_visibility import _branch, _join_main


def _row(account_id: str, name: str) -> dict[str, object]:
    return {"account_id": account_id, "account_name": name}


def _move_main_rows_into_member(session: Session, project: Project) -> uuid.UUID:
    """Make every Main row of the layered tables a merged branch's, as a merge leaves them."""

    member = _branch(session, project, "merged")
    _join_main(session, project, member)
    for table in sorted(LAYERED_TABLES):
        has_project = session.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = 'project_id'"
            ),
            {"table": table},
        ).first()
        if has_project is None:
            continue
        session.execute(
            text(
                f"UPDATE {table} SET project_branch_id = :member "
                "WHERE project_id = :project AND project_branch_id IS NULL"
            ),
            {"member": member.id, "project": project.id},
        )
    session.commit()
    return member.id


def _contributions(session: Session, mapping: TabularOntologyMapping) -> dict[str, list]:
    rows = session.scalars(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping.id,
            col(EntityTabularContribution.entity_id).is_not(None),
        )
    ).all()
    by_account: dict[str, list] = {}
    for row in rows:
        by_account.setdefault(row.identity_values["account_id"], []).append(row.id)
    return by_account


def _materialize(session: Session, project: Project, mapping, table) -> None:
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    assert run.status == "completed", run.error


def test_main_reingest_matches_merged_entities_and_their_evidence(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    rows = {table.id: [_row("acct-1", "Acme"), _row("acct-2", "Beta")]}
    _patch_rows(monkeypatch, rows)
    _materialize(db_session, project, mapping, table)

    # Beta leaves the source; its entity is archived and its evidence retired.
    rows[table.id] = [_row("acct-1", "Acme")]
    table.row_count = 1
    db_session.add(table)
    db_session.commit()
    _materialize(db_session, project, mapping, table)
    entities = {entity.canonical_name: entity for entity in _entities(db_session, project)}
    assert entities["Beta"].archived_at is not None
    acme_id, beta_id = entities["Acme"].id, entities["Beta"].id
    acme_contribution = _contributions(db_session, mapping)["acct-1"]

    member_id = _move_main_rows_into_member(db_session, project)
    db_session.expire_all()
    assert db_session.get(Entity, acme_id).project_branch_id == member_id

    # Main ingests again: Acme is renamed and Beta returns.
    rows[table.id] = [_row("acct-1", "Acme Renewed"), _row("acct-2", "Beta Returns")]
    table.row_count = 2
    db_session.add(table)
    db_session.commit()
    _materialize(db_session, project, mapping, table)

    entities = _entities(db_session, project)
    assert sorted(entity.id for entity in entities) == sorted([acme_id, beta_id])
    by_id = {entity.id: entity for entity in entities}
    assert by_id[acme_id].canonical_name == "Acme Renewed"
    assert by_id[beta_id].canonical_name == "Beta Returns"
    assert by_id[beta_id].archived_at is None
    contributions = _contributions(db_session, mapping)
    assert contributions["acct-1"] == acme_contribution
    assert len(contributions["acct-2"]) == 1
