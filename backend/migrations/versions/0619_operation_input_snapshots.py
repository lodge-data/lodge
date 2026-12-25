"""Store function-backed operation input snapshots outside the run result.

A function-backed operation's graph snapshot was copied whole into
``ontology_operation_runs.result`` and counted against the 256,000-byte result
bound, so a modest episode graph failed the run even when the function's own
output was small. Each run's exact input now lives in
``ontology_operation_input_snapshots`` as the canonical JSON its recorded
SHA-256 covers, and the run keeps a compact index in its place.

Existing runs are moved in this revision: every ``result.graph_snapshot`` is
re-encoded canonically, checked against the run's recorded
``graph_snapshot_sha256``, stored, and replaced by its index. A run whose
snapshot does not reproduce its digest fails the migration and is named, rather
than being stored with a digest that no longer describes it. The downgrade puts
every stored snapshot back into its run's result.

Revision ID: 0619
Revises: 0618
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.models.knowledge.ontology_operation_input_snapshots import (
    INPUT_SNAPSHOT_IMMUTABLE_FUNCTION_SQL,
    INPUT_SNAPSHOT_IMMUTABLE_TRIGGER_SQL,
)

revision = "0619"
down_revision = "0618"
branch_labels = None
depends_on = None

_TABLE = "ontology_operation_input_snapshots"
_BATCH = 200


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_ontology_operation_input_snapshot_sha256",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(snapshot::jsonb) = 'object'",
            name="ck_ontology_operation_input_snapshot_object",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["operation_run_id"], ["ontology_operation_runs.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "uq_ontology_operation_input_snapshot_run",
        _TABLE,
        ["operation_run_id"],
        unique=True,
    )
    op.create_index(
        "ix_ontology_operation_input_snapshots_project_branch_id",
        _TABLE,
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index("ix_ontology_operation_input_snapshots_tenant_id", _TABLE, ["tenant_id"])
    op.create_index("ix_ontology_operation_input_snapshots_project_id", _TABLE, ["project_id"])
    op.execute(INPUT_SNAPSHOT_IMMUTABLE_FUNCTION_SQL)
    op.execute(INPUT_SNAPSHOT_IMMUTABLE_TRIGGER_SQL)
    _move_embedded_snapshots(op.get_bind())


def downgrade() -> None:
    op.execute(
        f"""
        UPDATE ontology_operation_runs AS run
        SET result = (run.result - 'graph_snapshot_index')
            || jsonb_build_object('graph_snapshot', snapshot.snapshot::jsonb)
        FROM {_TABLE} AS snapshot
        WHERE snapshot.operation_run_id = run.id
        """
    )
    op.drop_table(_TABLE)
    op.execute("DROP FUNCTION IF EXISTS reject_ontology_operation_input_snapshot_rewrite()")


def _move_embedded_snapshots(connection: sa.engine.Connection) -> None:
    run_ids = [
        str(run_id)
        for run_id in connection.execute(
            sa.text(
                "SELECT id FROM ontology_operation_runs "
                "WHERE jsonb_exists(result, 'graph_snapshot') ORDER BY id"
            )
        ).scalars()
    ]
    failures: list[str] = []
    for start in range(0, len(run_ids), _BATCH):
        rows = connection.execute(
            sa.text(
                "SELECT id, tenant_id, project_id, project_branch_id, "
                "result -> 'graph_snapshot' AS snapshot, "
                "result ->> 'graph_snapshot_sha256' AS sha256 "
                "FROM ontology_operation_runs WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": run_ids[start : start + _BATCH]},
        ).all()
        for row in rows:
            moved = _moved_snapshot(row.snapshot, row.sha256)
            if moved is None:
                failures.append(str(row.id))
                continue
            encoded, index = moved
            connection.execute(
                sa.text(
                    f"INSERT INTO {_TABLE} (id, tenant_id, project_id, project_branch_id, "
                    "operation_run_id, sha256, snapshot) VALUES "
                    "(CAST(:id AS uuid), CAST(:tenant AS uuid), CAST(:project AS uuid), "
                    "CAST(:branch AS uuid), CAST(:run AS uuid), :sha, :snapshot)"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "tenant": _text(row.tenant_id),
                    "project": str(row.project_id),
                    "branch": _text(row.project_branch_id),
                    "run": str(row.id),
                    "sha": row.sha256,
                    "snapshot": encoded,
                },
            )
            connection.execute(
                sa.text(
                    "UPDATE ontology_operation_runs SET result = (result - 'graph_snapshot') "
                    "|| jsonb_build_object('graph_snapshot_index', CAST(:index AS jsonb)) "
                    "WHERE id = CAST(:run AS uuid)"
                ),
                {"index": json.dumps(index), "run": str(row.id)},
            )
    if failures:
        raise RuntimeError(
            "operation runs whose embedded graph_snapshot does not reproduce their recorded "
            f"graph_snapshot_sha256 ({len(failures)}): {', '.join(failures)}"
        )


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _moved_snapshot(snapshot: Any, sha256: Any) -> tuple[str, dict[str, Any]] | None:
    """Canonical text and index of an embedded snapshot, or None when it cannot be trusted."""

    if not isinstance(snapshot, dict) or not isinstance(sha256, str):
        return None
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(encoded.encode()).hexdigest() != sha256:
        return None
    try:
        index = {
            "schema_version": snapshot["schema_version"],
            "root_entity_id": snapshot["root_entity_id"],
            "entity_ids": [entity["id"] for entity in snapshot["entities"]],
            "relationship_ids": [edge["id"] for edge in snapshot["relationships"]],
            "traversal": snapshot["traversal"],
        }
    except (KeyError, TypeError):
        return None
    return encoded, index
