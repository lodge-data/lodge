"""Hold a written record only under the rules whose result for it can change.

A record hold hides a record from every reader but its writer until the
access worker classifies it. Source tables were hidden for seconds at a
time after every sync, although nothing about their access changed. Every connector sync
rewrites ``data_tables.columns`` (column statistics) and
``live_transaction_id``, and ``rule_reads_change`` treats any change to a
record that is not an entity or relationship as relevant. So the project's
constant rule for its source tables, which assigns the
same requirement to every table whatever it contains, re-held every table on
every sync.

Holds are now placed only under rules whose result can change:

* A rule whose selector certainly excludes the record before and after the
  write gave it no requirement and still gives none. Exclusion is decided only
  where the trigger row settles it: the record's type, and conditions on the
  row's own columns with string, boolean, null or missing values. Anything
  else, such as a property value, a number or an array, may still match.
* A rule whose inputs the write left unchanged keeps its current result. For
  entities and relationships that was already so. Other records are the JSON
  of their row, so the same input projection decides: identity, project,
  tenant, branch, archival and every field the rule reads.

An insert still holds under every rule that may select the new record, and a
write that changes the record's type also holds under the rules of its old
type (before, only the new type's rules were checked).

Per-rule hold rows stay: the worker releases each rule's row when that rule has
classified the record, and the record shows only when all of them are gone.

Revision ID: 0925_access_hold_relevant_writes
Revises: 0924_vector_collection_lock
"""

from pathlib import Path

from alembic import op

revision = "0925_access_hold_relevant_writes"
down_revision = "0924_vector_collection_lock"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_PREVIOUS = "0790_access_record_holds_selected_types.sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end]


def upgrade() -> None:
    op.execute((_SQL / "0925_access_hold_relevant_writes.sql").read_text())


def downgrade() -> None:
    for header in (
        "CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(\n",
        "CREATE OR REPLACE FUNCTION lodge_private.on_record_insert(",
        "CREATE OR REPLACE FUNCTION lodge_private.on_record_update(",
    ):
        op.execute(_function(_PREVIOUS, header))
    op.execute("DROP FUNCTION lodge_private.hold_reads_change(jsonb, text, jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.rule_may_select_row(jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.access_condition_excludes(jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.access_row_field(jsonb, text[])")
