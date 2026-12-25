"""Mandatory access markings: vocabulary, authority, eligibility.

Three tables, no data migration. Nothing is backfilled because there is nothing
to backfill from: the ``__lodge_policy__`` blocks in entity properties are a
DIFFERENT mechanism (a per-record capability requirement, not a classification),
they stay exactly where they are, and converting them is the read gate's problem
rather than this revision's. Assuming otherwise and folding them in here would
turn a capability requirement into a marking, which is a change of meaning
disguised as a migration.

Every ``blocks_*`` column defaults to TRUE. A marking somebody created and did
not finish configuring must restrict rather than permit -- and a server_default
is set on BOTH the migration and the model, because a COPY writer that names
neither hits a NotNullViolation on a column the model appears to default.

``approved_by`` on eligibility is NOT NULL with ``ON DELETE RESTRICT``: deleting a
user is refused while their clearance approvals stand. That is deliberate
friction. A clearance whose approver has evaporated cannot be told apart from one
nobody ever approved, so the operator has to reassign or revoke it on purpose.

Downgrade drops all three. Safe in a way most downgrades are not: no other table
references them yet, so there is nothing to strand -- which is only true while
assignments have not shipped, and is worth knowing when the next revision adds
them.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0449"
down_revision: Union[str, None] = "0448"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KINDS = ("pii", "phi", "pci", "export_controlled", "legal_hold", "confidential", "custom")


def upgrade() -> None:
    op.create_table(
        "access_markings",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("blocks_read", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("blocks_export", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("blocks_embed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("blocks_agent", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("blocks_aggregate", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("propagates", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "sealed_by_default", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "code", name="uq_access_marking_tenant_code"),
        sa.CheckConstraint(
            f"kind IN ({', '.join(repr(k) for k in _KINDS)})", name="ck_access_marking_kind"
        ),
        sa.CheckConstraint("length(btrim(code)) > 0", name="ck_access_marking_code_present"),
        sa.CheckConstraint(
            "length(btrim(display_name)) > 0", name="ck_access_marking_display_name_present"
        ),
        sa.CheckConstraint("version >= 1", name="ck_access_marking_version_positive"),
    )
    op.create_index("ix_access_marking_tenant_kind", "access_markings", ["tenant_id", "kind"])
    op.create_index("ix_access_markings_code", "access_markings", ["code"])
    # The CASCADE/SET NULL FKs need their own index or deleting a tenant or user
    # sequentially scans this table.
    op.create_index("ix_access_markings_tenant_id", "access_markings", ["tenant_id"])
    op.create_index("ix_access_markings_created_by", "access_markings", ["created_by"])

    for table, extra_columns, extra_constraints in (
        (
            "access_marking_authorities",
            [
                sa.Column(
                    "may_grant", sa.Boolean(), nullable=False, server_default=sa.text("false")
                ),
                sa.Column(
                    "may_assign", sa.Boolean(), nullable=False, server_default=sa.text("false")
                ),
                sa.Column(
                    "may_remove", sa.Boolean(), nullable=False, server_default=sa.text("false")
                ),
                sa.Column(
                    "granted_by",
                    sa.Uuid(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ],
            [
                sa.CheckConstraint(
                    "may_grant OR may_assign OR may_remove",
                    name="ck_access_marking_authority_confers_something",
                ),
            ],
        ),
        (
            "access_marking_eligibilities",
            [
                sa.Column(
                    "approved_by",
                    sa.Uuid(),
                    sa.ForeignKey("users.id", ondelete="RESTRICT"),
                    nullable=False,
                ),
                sa.Column("justification", sa.String(length=2000), nullable=True),
            ],
            [],
        ),
    ):
        short = "authority" if table.endswith("authorities") else "eligibility"
        op.create_table(
            table,
            sa.Column(
                "id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")
            ),
            sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=True),
            sa.Column(
                "marking_id",
                sa.Uuid(),
                sa.ForeignKey("access_markings.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True
            ),
            sa.Column(
                "group_id",
                sa.Uuid(),
                sa.ForeignKey("groups.id", ondelete="CASCADE"),
                nullable=True,
            ),
            *extra_columns,
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.CheckConstraint(
                "(user_id IS NULL) <> (group_id IS NULL)",
                name=f"ck_access_marking_{short}_one_principal",
            ),
            *extra_constraints,
        )
        # NULLS NOT DISTINCT, added as raw DDL because the pair of principal
        # columns is an exclusive OR: exactly one is always NULL, so under the
        # default NULLS DISTINCT no two rows for the same group could ever
        # collide and the same principal could be granted twice.
        #
        # This is the construct that collapsed contribution provenance in 0393,
        # so the direction matters: there it merged rows that were meant to stay
        # distinct. Here the columns it applies to are never both populated and
        # the third column (marking_id) is NOT NULL, so it can only ever merge
        # two rows that name the same marking and the same single principal --
        # which is the duplicate it exists to prevent.
        op.execute(
            sa.text(
                f"ALTER TABLE {table} ADD CONSTRAINT uq_access_marking_{short}_principal "
                "UNIQUE NULLS NOT DISTINCT (marking_id, user_id, group_id)"
            )
        )
        op.create_index(f"ix_access_marking_{short}_marking", table, ["marking_id"])
        op.create_index(f"ix_access_marking_{short}_user", table, ["user_id"])
        op.create_index(f"ix_access_marking_{short}_group", table, ["group_id"])
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])

    op.create_index(
        "ix_access_marking_authorities_granted_by", "access_marking_authorities", ["granted_by"]
    )
    op.create_index(
        "ix_access_marking_eligibilities_approved_by",
        "access_marking_eligibilities",
        ["approved_by"],
    )


def downgrade() -> None:
    op.drop_table("access_marking_eligibilities")
    op.drop_table("access_marking_authorities")
    op.drop_table("access_markings")
