"""Record holds follow the rule's selected types; writers keep their own rows.

`on_record_insert` and `on_record_update` held every new or changed entity
whenever any classification rule selected the entity kind, because the hold
ignored `selector.entity_types`. A held row is invisible to every reader,
including the transaction that wrote it, so creating a record of any type in a
project with a type-limited rule failed. Holds now apply only to the types a
rule selects, and the transaction that placed a hold may still read the row it
wrote. Every other reader waits for the governance pass as before.

The protected-input guard refused every new row of a kind a grant rule
watches unless the writer held key authority, so ordinary creates failed in
any governed project. A new entity carries no access evidence and grant
evaluation admits only attested rows, so creating one now needs only write
access and stays inert for grants until a person with authority or an approved
source attests it. Inserting a relationship of a type a grant path follows,
and changing existing protected inputs, still require authority.

Any entity or relationship write in a project with a relationship-based grant
withdrew every grant in the project until the next refresh, including role and
capability grants that read no records. The writer then lost sight of the row
it had just written, so linking two classified records failed. Only grants of
rules that actually read the change are withdrawn now: a relationship write only
for rules whose paths name its type, an entity write only when it changed the
record's projection for the rule (type, archival, branch or a field the rule
reads). An insert only adds keys, so it queues a refresh without withdrawing.
Updates hold a record only under the classification rules whose inputs they
changed, so a pipeline rewriting unrelated fields hides nothing. For the same
reason an authorized edit no longer rewrites its edit approval (a no-op update fired the
approval trigger, which withdrew every grant in the project), and inserting an
approval, which only admits more inputs, queues a refresh without withdrawing.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0790"
down_revision = "0789"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_GUARD = "lodge_private.guard_grant_input_statement()"
_REFUSE_INSERTS = "AND ($3='grant_inputs' OR before IS NOT NULL)"
_INERT_INSERTS = (
    "AND (before IS NOT NULL OR ($3='grant_inputs' "
    "AND lodge_private.grant_insert_protected($4,$2,a)))"
)


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _replace_guard_clause(old: str, new: str) -> None:
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{_GUARD}'::regprocedure)"))
    if definition.count(old) != 1:
        raise RuntimeError(f"{_GUARD} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def upgrade() -> None:
    op.execute((_SQL / "0790_access_record_holds_selected_types.sql").read_text())
    _replace_guard_clause(_REFUSE_INSERTS, _INERT_INSERTS)


def downgrade() -> None:
    _replace_guard_clause(_INERT_INSERTS, _REFUSE_INSERTS)
    for file, header in (
        ("0692_access_change_triggers.sql", "CREATE FUNCTION lodge_private.rules_select("),
        ("0692_access_change_triggers.sql", "CREATE FUNCTION lodge_private.on_record_insert("),
        (
            "0693_access_refresh_barriers.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.on_record_update(",
        ),
        (
            "0704b_access_rule_fanout.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(",
        ),
        ("0699_access_operations.sql", "CREATE OR REPLACE FUNCTION lodge_access_held_targets("),
        (
            "0693_access_refresh_barriers.sql",
            "CREATE FUNCTION lodge_private.invalidate_rule_dependents(",
        ),
        (
            "0693_access_refresh_barriers.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change(",
        ),
        (
            "0698_access_input_evidence.sql",
            "CREATE FUNCTION lodge_private.attest_guarded_access_inputs(",
        ),
    ):
        op.execute(_function(file, header))
    for file, header in (
        (
            "0693_access_refresh_barriers.sql",
            "CREATE FUNCTION lodge_private.on_related_record_insert(",
        ),
        (
            "0693_access_refresh_barriers.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.on_relationship_delete(",
        ),
    ):
        op.execute(_function(file, header))
    op.execute("DROP FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.hold_access_record(uuid, text, uuid, jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.rule_reads_change(jsonb, text, jsonb, jsonb, boolean)")
    op.execute("DROP FUNCTION lodge_private.access_input_changed(jsonb, text, jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.grant_insert_protected(uuid, text, jsonb)")
    op.execute("DROP FUNCTION lodge_private.rules_select(uuid, text, text)")
    op.execute("DROP FUNCTION lodge_private.access_record_type(text, uuid)")
    op.execute("DROP FUNCTION lodge_private.rule_selects_type(jsonb, text)")
    op.execute("ALTER TABLE lodge_private.access_record_holds DROP COLUMN writer_xact")
