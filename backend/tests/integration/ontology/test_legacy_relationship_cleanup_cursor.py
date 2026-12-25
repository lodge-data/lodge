"""Exercise the deployed ORM cursor against PostgreSQL with sparse references."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import project_branch_scope
from backend.modules.ontology.tabular_mapping.materialization import stale_output_rows
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope


@pytest.mark.parametrize("tenant_id", [None, uuid.UUID(int=10)])
@pytest.mark.parametrize("delta", [False, True])
def test_cleanup_pages_preserve_scope_and_survive_deleted_references(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tenant_id, delta: bool
):
    # Shadow only this connection's table: the real ORM and branch middleware
    # query it, while adversarial cross-scope rows need no unrelated FK fixture.
    db_session.execute(
        text("CREATE TEMP TABLE cleanup_relationships (id uuid PRIMARY KEY) ON COMMIT DROP")
    )
    db_session.execute(
        text("""
        CREATE TEMP TABLE entity_tabular_contributions (
            id uuid PRIMARY KEY, tenant_id uuid, project_id uuid,
            project_branch_id uuid, mapping_id uuid, row_key text NOT NULL,
            relationship_id uuid REFERENCES cleanup_relationships(id) ON DELETE SET NULL,
            relationship_key text
        ) ON COMMIT DROP
    """)
    )
    db_session.execute(
        text("""
        CREATE INDEX cleanup_legacy_idx ON entity_tabular_contributions
            (tenant_id, mapping_id, row_key, id) WHERE relationship_id IS NOT NULL
    """)
    )
    project, branch, sibling, mapping, predecessor = [uuid.uuid4() for _ in range(5)]
    expected = set()
    for index in range(36):
        scope = index % 6
        row = {
            "id": uuid.UUID(int=index + 1),
            "tenant": tenant_id,
            "project": project,
            "branch": None if scope == 0 else branch,
            "mapping": mapping if index < 18 else predecessor,
            "key": str(index // 3),
            "relationship": uuid.UUID(int=100 + index),
        }
        if scope == 2:
            row["branch"] = sibling
        elif scope == 3:
            row["tenant"] = uuid.UUID(int=11)
        elif scope == 4:
            row["project"] = uuid.UUID(int=12)
        elif scope == 5:
            row["relationship"] = None
        if scope in (0, 1) and (not delta or row["key"] in ("0", "6")):
            expected.add(row["id"])
        if row["relationship"] is not None:
            db_session.execute(
                text("INSERT INTO cleanup_relationships VALUES (:relationship)"), row
            )
        db_session.execute(
            text("""
            INSERT INTO entity_tabular_contributions VALUES
                (:id,:tenant,:project,:branch,:mapping,:key,:relationship,'edge')
        """),
            row,
        )
    affected = None
    if delta:
        db_session.execute(
            text("""
            CREATE TEMP TABLE tabular_materialization_run_keys
                (run_id uuid, generation uuid, kind text, key text) ON COMMIT DROP
        """)
        )
        affected = AffectedRowScope(uuid.uuid4(), uuid.uuid4())
        db_session.execute(
            text("""
            INSERT INTO tabular_materialization_run_keys VALUES
                (:run,:generation,'affected_row_key','0'),
                (:run,:generation,'affected_row_key','6'),
                (:run,:wrong_generation,'affected_row_key','2')
        """),
            {
                "run": affected.run_id,
                "generation": affected.generation,
                "wrong_generation": uuid.uuid4(),
            },
        )
    monkeypatch.setattr(stale_output_rows, "STALE_RELATIONSHIP_SCAN_BATCH_SIZE", 1)
    seen = []
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT entity_tabular_contributions.id"):
            statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch):
            batches = stale_output_rows._relationship_contribution_batches(
                db_session,
                project_id=project,
                mapping_ids=[mapping, predecessor, mapping],
                tenant_id=tenant_id,
                affected_scope=affected,
            )
            for page_number, batch in enumerate(batches):
                assert page_number < 36, "cursor must advance across every scoped reference"
                assert len(batch) <= 1
                for row_id, _key, _relationship in batch:
                    assert _relationship is not None
                    seen.append(row_id)
                    # Physical relationship deletion sets contribution FK NULL;
                    # the cursor must not restart or lose a duplicate row key.
                    db_session.execute(
                        text("""
                        DELETE FROM cleanup_relationships WHERE id=:id
                    """),
                        {"id": _relationship},
                    )
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture)
    assert set(seen) == expected
    assert len(seen) == len(expected)
    assert statements
    assert all("relationship_id IS NOT NULL" in sql for sql in statements)
    assert all(
        "ORDER BY entity_tabular_contributions.row_key, entity_tabular_contributions.id" in sql
        for sql in statements
    )


def test_sparse_cleanup_uses_partial_mapping_index(db_session: Session):
    """A mapping with only modern entity rows must not visit their heap pages."""
    db_session.execute(
        text("""
        CREATE TEMP TABLE entity_tabular_contributions (
            id uuid, tenant_id uuid, mapping_id uuid, project_id uuid,
            project_branch_id uuid, row_key text, relationship_id uuid, relationship_key text
        ) ON COMMIT DROP
    """)
    )
    db_session.execute(
        text("""
        INSERT INTO entity_tabular_contributions
        SELECT md5(n::text)::uuid, :tenant, :mapping, :project, NULL,
               n::text, NULL, NULL FROM generate_series(1, 5000) n
    """),
        {"tenant": uuid.UUID(int=1), "mapping": uuid.UUID(int=2), "project": uuid.UUID(int=3)},
    )
    db_session.execute(
        text("""
        CREATE INDEX cleanup_sparse_legacy_idx ON entity_tabular_contributions
        (tenant_id,mapping_id,row_key,id) WHERE relationship_id IS NOT NULL
    """)
    )
    analyze_table(db_session, "entity_tabular_contributions")
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT entity_tabular_contributions.id"):
            statements.append((statement, parameters))

    event.listen(db_session.get_bind(), "before_cursor_execute", capture)
    try:
        with project_branch_scope(None):
            assert (
                list(
                    stale_output_rows._relationship_contribution_batches(
                        db_session,
                        project_id=uuid.UUID(int=3),
                        mapping_ids=[uuid.UUID(int=2)],
                        tenant_id=uuid.UUID(int=1),
                    )
                )
                == []
            )
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture)
    assert len(statements) == 1
    sql, params = statements[0]
    # Verify an index path exists even when this fixture's partial index is empty.
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = (
        db_session.connection()
        .exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        .scalar_one()[0]["Plan"]
    )
    nodes = [plan]
    index_nodes = []
    while nodes:
        node = nodes.pop()
        assert node["Node Type"] != "Seq Scan"
        if node.get("Index Name") == "cleanup_sparse_legacy_idx":
            index_nodes.append(node)
        nodes.extend(node.get("Plans", []))
    assert len(index_nodes) == 1
    assert index_nodes[0]["Actual Rows"] == 0
    assert index_nodes[0].get("Rows Removed by Filter", 0) == 0
