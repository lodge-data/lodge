"""Index the policy-carrying minority the geographic reads have to subtract.

Every geographic surface answers "where is this thing", so every one of them
has to remove the entities whose object policy denies the caller BEFORE it
reports a count. Through 0406 the only way it could ask was
``e.properties -> '__lodge_policy__' IS NULL`` evaluated on the joined
``entities`` row: a heap filter that detoasts ``properties`` for every node a
viewport holds -- up to ``GEO_IN_BBOX_COUNT_CAP`` of them -- on every pan and
every zoom, to read a one-bit answer that is false for almost all of them.

This index holds only the rows that carry a policy block at all, so the read
paths can ask the question as an anti-join (``NOT EXISTS`` over a second
``entities`` alias) that probes a small index by id and never touches the
protected column. ``properties`` is not in the index and does not need to be:
the presence test is the index predicate itself, and the surviving carriers
are so few that reading their policy blocks is bounded work.

WHY THE FLAG IS NOT DENORMALIZED ONTO THE PROJECTION NODES
----------------------------------------------------------
``network_graph_projection_nodes`` already carries ``geo_x``/``geo_y``/
``geo_lod_rank``, so a ``policy_restricted`` boolean beside them would make
both the node selection and every count index-only with no ``entities`` join
at all. It is not done, and the reason is maintenance, not effort.

That column would have to be rewritten every time an entity gains or loses a
policy block, and nothing in the projection observes that event. The node rows
are written by the materializer and the placement pass; the placement
signature observes ``entity_geo_positions`` and the type registry only, and the
geographic read path calls ``_projection_status(validate_freshness=False)``
(``api/network/projection_state.py``), which deliberately does NOT re-derive
the graph signature -- it accepts the stored projection as fresh. So a facility
classified after its projection was built would keep a stale
``policy_restricted = false`` and keep being served, which is the exact
disclosure this whole change exists to close, made harder to see because it
would look like it was handled. A denormalized copy whose only staleness mode
is fail-open is worse than a join.

Revision ID: 0409
Revises: 0408
"""

from alembic import op

revision = "0409"
down_revision = "0408"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_entities_policy_carrying"

# The reserved key from ``modules/ontology/policies/service.ONTOLOGY_POLICY_KEY``,
# repeated as text because a migration must not import application code.
#
# Key existence is spelled ``-> key IS NOT NULL`` and NOT with the ``?``
# operator, because ``entities.properties`` is a ``json`` column, not ``jsonb``.
# ``?`` is jsonb-only, so the ``?`` form fails outright here with "operator does
# not exist: json ? unknown". The model declares ``JSONB`` for this column and
# the test schema is built from the model, so the two disagree and a jsonb-only
# operator passes every test and then errors in production. (There is already
# one live instance of that mistake: see ``property_values/facets.py``.)
#
# ``-> key IS NOT NULL`` is true exactly when the key is present, JSON ``null``
# valued keys included, which is the conservative reading the read paths want:
# a key present but null is still a policy block as far as the map is concerned.
#
# The read paths must spell it CHARACTER FOR CHARACTER this way. Postgres proves
# a partial index usable by matching the query's quals against the index
# predicate at plan time, and a differently-spelled equivalent -- a bound
# parameter in place of the literal, ``->>`` in place of ``->`` -- is not
# recognized as the same expression, so the index would sit unused and the
# anti-join would fall back to the detoast-per-row filter it replaces.
_PREDICATE = "(properties -> '__lodge_policy__') IS NOT NULL"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON entities (id) WHERE {_PREDICATE}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
