"""Completing an input approval keeps everyone's access; narrowing withdraws only what it reads.

The approval trigger treated every update of an input approval as a narrowing
change and withdrew every rule grant in the project, then queued a refresh.
The governance worker completes each approval with an update, so a project
reviewing many mapping approvals lost all of its role, capability and linked
record grants on every completion, and kept losing them for as long as
approvals remained: owners and administrators saw no governed records for
hours. Completing an approval only admits more inputs, so it now queues the
refresh without withdrawing anything.

Revoking or deleting an approval, or changing a mapping an approval pinned,
can still narrow access, but only for rules that read approved record content.
Those changes now withdraw the grants of the approval's own rule, or of the
rules approved from that mapping, instead of every grant in the project. Grants
from rules that read no records (roles, capabilities, constant scopes) stay in
force throughout. A mapping update that only moves updated_at withdraws nothing.
"""

from pathlib import Path

from alembic import op

revision = "0877_input_change_grant_scope"
down_revision = "0876_relationship_index_latency"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0877_input_change_grant_scope.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        _function(
            "0790_access_record_holds_selected_types.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change(",
        )
    )
    op.execute(
        _function(
            "0698_access_input_evidence.sql",
            "CREATE FUNCTION lodge_revoke_access_input_approval(",
        )
    )
    op.execute("DROP FUNCTION lodge_private.revoke_input_rule_grants(uuid, uuid[])")
    op.execute("DROP FUNCTION lodge_private.grant_rule_reads_inputs(jsonb)")
