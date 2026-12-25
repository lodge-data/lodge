"""D1: a layered merge promotes the facts a branch wrote on untouched Main rows.

The branch is the source of record (docs/architecture/project-branch-layered-main.md, D1).
On the layered-merge fixture plus ``layered_merge_foreign.add_foreign_facts``:

- a singleton fact replaces Main's row with the same key (branch wins);
- evidence identical to a Main row stays behind, distinct evidence is appended,
  and a promoted claim's subject assignment never duplicates Main's;
- the merge report and the branch review API count them;
- a later branch reads them as Main and can replace them in turn;
- compaction folds them into base without changing Main;
- a cancelled merge hands the duplicate evidence back to the branch.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge_layered_foreign import (
    POLICY_APPEND,
    POLICY_REPLACE,
    policy,
)
from backend.modules.project_branches.merge_layered_plan import STAGES, fact_columns
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.support.layered_merge_fixture import (
    _commit_everything,
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.layered_merge_followup import named
from backend.tests.support.layered_merge_foreign import (
    DUPLICATES,
    MAIN_ON_KEEP,
    add_foreign_facts,
    rows_on_keep,
)
from backend.tests.support.layered_merge_rows import LayeredMergeFixture, entity_row
from backend.tests.support.main_compaction import compact
from backend.tests.support.main_visible_state import branch_visible_state, main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


class _Stopped(Exception):
    pass


@pytest.fixture
def world(db_session: Session, project: Project, admin_user: User) -> LayeredMergeFixture:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    fixture = build_layered_merge_fixture(db_session, project)
    add_foreign_facts(db_session, fixture, admin_user.id)
    return fixture


def _main(session: Session, fixture: LayeredMergeFixture) -> dict[str, Any]:
    project = fixture.project
    return main_visible_state(
        session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )


def _label(session: Session, table: str, fixture: LayeredMergeFixture, name: str) -> Any:
    return session.execute(
        text(f"SELECT project_branch_id FROM {table} WHERE id = :id"),
        {"id": named(fixture, name)},
    ).scalar_one()


def test_every_registry_fact_table_has_a_promotion_policy() -> None:
    policies = {column.table: policy(column.table) for column in fact_columns()}
    assert policies["entity_identifier_claims"] == POLICY_APPEND
    assert policies["ontology_property_provenance"] == POLICY_APPEND
    assert policies["entity_embeddings"] == POLICY_REPLACE
    assert policies["entity_profiles"] == POLICY_REPLACE
    assert policies["ontology_entity_contributions"] == POLICY_REPLACE


def test_facts_on_untouched_main_rows_are_promoted_by_table_policy(
    db_session: Session, world: LayeredMergeFixture
) -> None:
    before = rows_on_keep(_main(db_session, world))
    assert before["entity_embeddings"] == {"main_keep_embedding"}

    report = run_merge(db_session, world)

    assert rows_on_keep(_main(db_session, world)) == MAIN_ON_KEEP
    residual = report["layered"]["residual_branch_id"]
    for table, name in DUPLICATES.items():
        assert str(_label(db_session, table, world, name)) == residual, table
    # Promoted rows keep the branch label: Main by membership, not relabelled.
    assert _label(db_session, "entity_embeddings", world, "keep_embedding") == world.branch.id
    replaced = report["entity_facts"]["replaced_by_foreign_facts"]
    assert replaced["entity_embeddings"] == 1

    check = next(c for c in report["checks"]["checks"] if c["name"] == "foreign_facts")
    assert check["status"] == "passed" and check["informational"] is True
    tables = {entry["table"]: entry for entry in check["tables"]}
    assert tables["entity_identifier_claims"] == {
        "table": "entity_identifier_claims",
        "target_kind": "entity",
        "targets": 1,
        "facts": 3,
        "policy": "append",
    }
    assert tables["entity_embeddings"]["policy"] == "replace"
    assert "3 identifier claims on 1 existing Main entities" in check["detail"]


def test_the_branch_review_reports_facts_on_main_rows(
    db_session: Session, world: LayeredMergeFixture, admin_client: TestClient
) -> None:
    statements: list[str] = []

    def capture(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement.lower())

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        response = admin_client.get(f"/api/admin/pipelines/branches/{world.branch.id}/changes")
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    assert not any("count(" in sql and "foreign_targets" in sql for sql in statements)
    body = response.json()
    tables = {entry["table"]: entry for entry in body["foreign_facts"]}
    assert tables["entity_identifier_claims"]["policy"] == "append"
    assert tables["entity_embeddings"]["policy"] == "replace"
    # The review stays bounded: which tables, not how many.
    assert tables["entity_identifier_claims"]["facts"] is None
    check = next(c for c in body["checks"] if c["name"] == "foreign_facts")
    assert "identifier claims on existing Main entities" in check["detail"]


def _later_branch(session: Session, fixture: LayeredMergeFixture) -> LayeredMergeFixture:
    """A branch created after the merge that writes its own embedding of ``keep``."""

    later = LayeredMergeFixture(fixture.project, fixture.branch, fixture.labels)
    branch = ProjectBranch(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        name="Later branch",
        clock_at=datetime.now(timezone.utc),
    )
    later.add(session, "later", branch)
    session.commit()
    later.branch = branch
    with selected_branch_scope(branch.id):
        later.add(session, "later_entity", entity_row(later, "later", project_branch_id=branch.id))
        later.add(
            session,
            "later_embedding",
            EntityEmbedding(
                tenant_id=fixture.project.tenant_id,
                project_id=fixture.project.id,
                project_branch_id=branch.id,
                entity_id=named(fixture, "keep"),
                entity_type_name="player",
                model_version="fixture-v1",
                rendered_hash="later",
                embedding=[0.3] * EMBEDDING_DIMENSION,
            ),
        )
        _commit_everything(session, branch)
        session.commit()
    return later


def test_a_later_branch_reads_promoted_facts_as_main_and_compaction_keeps_them(
    db_session: Session, world: LayeredMergeFixture
) -> None:
    run_merge(db_session, world)
    merged = _main(db_session, world)
    later = _later_branch(db_session, world)
    project = world.project

    def later_view() -> dict[str, set[str]]:
        return rows_on_keep(
            branch_visible_state(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                labels=world.labels,
                branch_id=later.branch.id,
            )
        )

    assert later_view() == {
        **MAIN_ON_KEEP,
        "entity_embeddings": {"keep_embedding", "later_embedding"},
    }

    outcome, _progress = compact(db_session, world.branch.id)
    assert outcome == "compacted"
    assert _main(db_session, world) == merged
    assert _label(db_session, "entity_embeddings", world, "keep_embedding") is None
    assert _label(db_session, "entity_identifier_claims", world, "keep_claim_new") is None

    # The later branch's fact on the promoted row replaces it in turn.
    run_merge(db_session, later)
    assert rows_on_keep(_main(db_session, world)) == {
        **MAIN_ON_KEEP,
        "entity_embeddings": {"later_embedding"},
    }


def test_a_cancelled_merge_hands_back_the_duplicate_evidence(
    db_session: Session, world: LayeredMergeFixture
) -> None:
    before = _main(db_session, world)
    run = claim_merge(db_session, world)

    def stop_in_flip() -> None:
        layered = (run.report or {}).get("layered")
        if layered and len(layered["done"]) == len(STAGES):
            raise _Stopped("stopped in the flip")

    with pytest.raises(_Stopped):
        run_merge(db_session, world, run=run, checkpoint=stop_in_flip)
    db_session.rollback()
    db_session.refresh(run)
    residual = run.report["layered"]["residual_branch_id"]
    for table, name in DUPLICATES.items():
        assert str(_label(db_session, table, world, name)) == residual, table
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="failed")
    db_session.expire_all()
    for table, name in DUPLICATES.items():
        assert _label(db_session, table, world, name) == world.branch.id, table
    assert _main(db_session, world) == before
