"""Model source drafts, and versions a self-hosted runner trained.

* ``model_assets`` gain the revision counter and content hash of the editable source a video
  events model is developed from. Each revision's files are an immutable object in model
  storage, so the row stays small. Both columns are catalog-cheap: the hash is nullable and the
  counter has a constant default.
* ``model_runs`` gain ``result_summary``, the metrics a run measured, shown beside the run.
* A version a runner trained is a ``training_run`` version whose artifact is a code bundle, not
  an environment-locked tabular artifact, so the environment lock requirement also accepts a
  training version that carries a bundle. The CHECK only widens, so existing rows validate.

Revision ID: 0671
Revises: 0670
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0671"
down_revision = "0670"
branch_labels = None
depends_on = None

_LOCK_OLD = (
    "source_kind = 'uploaded_artifact' OR "
    "(environment_lock_key IS NOT NULL AND environment_lock_sha256 IS NOT NULL)"
)
_LOCK_NEW = (
    "source_kind = 'uploaded_artifact' OR "
    "(environment_lock_key IS NOT NULL AND environment_lock_sha256 IS NOT NULL) OR "
    "(source_kind = 'training_run' AND jsonb_exists(training_summary, 'bundle'))"
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column("model_assets", sa.Column("source_sha256", sa.String(length=64), nullable=True))
    op.add_column(
        "model_runs",
        sa.Column("result_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "model_assets",
        sa.Column("source_revision", sa.Integer(), server_default="0", nullable=False),
    )
    op.drop_constraint("ck_model_versions_environment_lock", "model_versions", type_="check")
    op.create_check_constraint("ck_model_versions_environment_lock", "model_versions", _LOCK_NEW)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    count = op.get_bind().execute(
        sa.text(
            "SELECT count(*) FROM model_versions WHERE source_kind = 'training_run' "
            "AND environment_lock_key IS NULL"
        )
    )
    if count.scalar_one():
        raise RuntimeError("cannot downgrade while runner-trained model versions exist")
    op.drop_constraint("ck_model_versions_environment_lock", "model_versions", type_="check")
    op.create_check_constraint("ck_model_versions_environment_lock", "model_versions", _LOCK_OLD)
    op.drop_column("model_runs", "result_summary")
    op.drop_column("model_assets", "source_revision")
    op.drop_column("model_assets", "source_sha256")
