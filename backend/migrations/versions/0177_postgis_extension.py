"""enable PostGIS extension (soft-fail when the package isn't installed).

Revision ID: 0177
Revises: 0176
Create Date: 2026-05-08 09:00:00.000000

Installs the PostGIS extension on the project database so the
geographic workspace can run spatial
predicates (``ST_Within``, ``ST_Intersects``, ``ST_DWithin``) on
any tables that grow native geometry columns later. The matching
custom Postgres image (``docker/postgres/Dockerfile``) ships the
PostGIS C library; this migration registers the SQL functions /
types in the ``lodge`` database.

Storage model: the ``GEOMETRY`` column type stores values as
WKT TEXT in Parquet.
``duckdb-spatial`` parses WKT on read for spatial predicates.
PostGIS in Postgres is *not* in the read path for
``GEOMETRY``-typed DataTable columns today -- it's pre-positioned
for future spatial-join endpoints + admin queries against
geometry-bearing tables.

Idempotent: ``CREATE EXTENSION IF NOT EXISTS`` is a no-op on
re-runs and on databases that already had PostGIS installed by
hand.

Soft-fail: production deployments may still be running the stock
``pgvector/pgvector`` image (no PostGIS shared library on disk),
in which case ``CREATE EXTENSION`` raises ``FeatureNotSupported``.
Halting the entire migration chain there blocks every subsequent
PR from shipping even though no current schema actually requires
PostGIS (geometry lives in Parquet WKT). Instead we catch that
specific error, log loudly, and continue. Future spatial-push-down
endpoints that need PostGIS at query time will surface a clear
runtime error pointing at the missing extension; the migration
chain itself stays unblocked. Operators who want PostGIS can
either rebuild the db image with the postgis package or run
``CREATE EXTENSION postgis`` manually after installing it.

The downgrade is safe in all states: because no Lodge schema
stores native PostgreSQL ``GEOMETRY`` columns (geometry lives in
Parquet TEXT), dropping the extension never breaks an existing
column. The only consequence of a downgrade is that any spatial
predicate written against PostGIS directly stops working until
the extension is re-created. Spatial push-down through
``duckdb-spatial`` (the path the geographic query endpoint
actually uses) is unaffected.
"""

from __future__ import annotations

import logging
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text
from sqlalchemy.exc import NotSupportedError

logger = logging.getLogger("alembic.runtime.migration")

revision: str = "0177"
down_revision: Union[str, None] = "0176"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()
    savepoint = connection.begin_nested()
    try:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    except NotSupportedError as exc:
        savepoint.rollback()
        # psycopg2 raises FeatureNotSupported (wrapped by SQLAlchemy
        # as NotSupportedError) when the postgis package isn't
        # installed on the Postgres host. See module docstring for
        # the soft-fail rationale. The SAVEPOINT rollback is required
        # because PostgreSQL marks the surrounding Alembic transaction
        # aborted after a failed CREATE EXTENSION.
        logger.warning(
            "0177: postgis extension is not available on this Postgres "
            "host -- skipping CREATE EXTENSION. Spatial endpoints that "
            "depend on PostGIS at query time will fail until the "
            "package is installed and the extension is created. "
            "Underlying error: %s",
            exc,
        )
    else:
        savepoint.commit()


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS postgis")
