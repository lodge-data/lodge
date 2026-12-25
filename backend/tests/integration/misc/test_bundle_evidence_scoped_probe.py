"""Exact legacy/bundled suppression parity and deployable view replacement."""

import uuid
from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from backend.models.knowledge.tabular_relationship_assertions import (
    LEGACY_ROW_BUNDLED_SQL,
    RELATIONSHIP_EVIDENCE_VIEW_SQL,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("same", True),
        ("null_scope", True),
        ("other_branch", False),
        ("other_tenant", False),
        ("other_project", False),
        ("other_mapping", False),
        ("other_row", False),
        ("other_relationship", False),
        ("other_evidence", False),
        ("nonbundled_key", False),
        ("malformed_mapping", False),
        ("uppercase_mapping", False),
        ("missing_mapping", False),
        ("extra_chunk", True),
    ],
)
def test_scoped_probe_preserves_legacy_suppression(db_session, change, expected):
    migration = import_module("backend.migrations.versions.0540_scoped_bundle_evidence_probe")
    old = LEGACY_ROW_BUNDLED_SQL.replace(migration._SCOPED_MAPPING, migration._LEGACY_MAPPING)
    assert old != LEGACY_ROW_BUNDLED_SQL
    db_session.execute(
        text("""
        CREATE TEMP TABLE tabular_relationship_bundles (
            branch_scope_id uuid, project_branch_id uuid, tenant_id uuid, project_id uuid,
            mapping_id uuid, row_key text, relationship_ids uuid[], evidence_ids uuid[]
        ) ON COMMIT DROP
    """)
    )
    project, tenant, branch, mapping, relationship, evidence = [uuid.uuid4() for _ in range(6)]
    mapping = uuid.UUID("abcdefab-abcd-abcd-abcd-abcdefabcdef")
    if change == "null_scope":
        tenant, branch = None, None
    bundle = dict(
        project=project,
        tenant=tenant,
        branch=branch,
        mapping=mapping,
        relationship=relationship,
        evidence=evidence,
        row="source",
    )
    db_session.execute(
        text("""
        INSERT INTO tabular_relationship_bundles VALUES (
            coalesce(CAST(:branch AS uuid),'00000000-0000-0000-0000-000000000000'::uuid),
            :branch,:tenant,:project,:mapping,:row,
            ARRAY[CAST(:relationship AS uuid)],ARRAY[CAST(:evidence AS uuid)])
    """),
        bundle,
    )
    if change == "extra_chunk":
        extra = dict(bundle, relationship=uuid.uuid4(), evidence=uuid.uuid4())
        db_session.execute(
            text("""
            INSERT INTO tabular_relationship_bundles SELECT branch_scope_id,
                project_branch_id,tenant_id,project_id,mapping_id,row_key,
                ARRAY[CAST(:relationship AS uuid)],ARRAY[CAST(:evidence AS uuid)]
            FROM tabular_relationship_bundles
        """),
            extra,
        )
    legacy = dict(
        bundle, projector=f"tabular_relationship_join:{mapping}", key=f"bundled:{evidence}"
    )
    if change in {"other_branch", "other_tenant", "other_project", "other_relationship"}:
        legacy[change.removeprefix("other_")] = uuid.uuid4()
    if change == "other_mapping":
        legacy["projector"] = f"tabular_relationship_join:{uuid.uuid4()}"
    if change == "other_row":
        legacy["row"] = "elsewhere"
    if change == "other_evidence":
        legacy["key"] = f"bundled:{uuid.uuid4()}"
    if change == "nonbundled_key":
        legacy["key"] = f"legacy:{evidence}"
    if change == "malformed_mapping":
        legacy["projector"] = "tabular_relationship_join:not-a-uuid"
    if change == "uppercase_mapping":
        legacy["projector"] = f"tabular_relationship_join:{str(mapping).upper()}"
    if change == "missing_mapping":
        legacy["projector"] = "tabular_relationship_join:"
    prefix = """WITH c AS (SELECT CAST(:project AS uuid) project_id,
        CAST(:tenant AS uuid) tenant_id,CAST(:branch AS uuid) project_branch_id,
        CAST(:projector AS text) projector_id,CAST(:key AS text) contribution_key,
        CAST(:relationship AS uuid) relationship_id,
        jsonb_build_object('row_key',CAST(:row AS text)) evidence_locator)
        SELECT """
    for predicate in (old, LEGACY_ROW_BUNDLED_SQL):
        assert (
            db_session.execute(text(prefix + predicate + " FROM c"), legacy).scalar_one()
            is expected
        )

    if change == "same":
        db_session.execute(
            text(
                "CREATE INDEX scoped_probe ON tabular_relationship_bundles "
                "(branch_scope_id,mapping_id,row_key)"
            )
        )
        db_session.execute(text("SET LOCAL enable_seqscan=off"))
        plan = db_session.execute(
            text("EXPLAIN (FORMAT JSON) " + prefix + LEGACY_ROW_BUNDLED_SQL + " FROM c"), legacy
        ).scalar_one()

        def index_conditions(node):
            found = [node.get("Index Cond", "")]
            for child in node.get("Plans", []):
                found.extend(index_conditions(child))
            return found

        assert any(
            all(key in condition for key in ("branch_scope_id", "mapping_id", "row_key"))
            for condition in index_conditions(plan[0]["Plan"])
        )


def test_view_migration_round_trip(db_session, monkeypatch):
    migration = import_module("backend.migrations.versions.0540_scoped_bundle_evidence_probe")
    assert migration.RELATIONSHIP_EVIDENCE_VIEW_SQL == RELATIONSHIP_EVIDENCE_VIEW_SQL
    monkeypatch.setattr(
        migration, "op", Operations(MigrationContext.configure(db_session.connection()))
    )
    with schema_owner(db_session):
        migration.upgrade()
    upgraded = db_session.execute(
        text("SELECT pg_get_viewdef('ontology_relationship_evidence'::regclass,true)")
    ).scalar_one()
    assert "bundle.branch_scope_id" in upgraded
    with schema_owner(db_session):
        migration.downgrade()
    downgraded = db_session.execute(
        text("SELECT pg_get_viewdef('ontology_relationship_evidence'::regclass,true)")
    ).scalar_one()
    assert "bundle.branch_scope_id" not in downgraded
    with schema_owner(db_session):
        migration.upgrade()
    assert (
        db_session.execute(
            text("SELECT pg_get_viewdef('ontology_relationship_evidence'::regclass,true)")
        ).scalar_one()
        == upgraded
    )
