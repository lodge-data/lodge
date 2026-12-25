"""Mandatory access markings: the classification vocabulary and who controls it.

A marking is a classification a tenant can attach to data -- ``PII``,
``EXPORT_CONTROLLED``, ``LEGAL_HOLD`` -- and the whole point of it is that it is
**mandatory**: it is not something the owner of a record can decide to ignore.
That single requirement is what shapes every table here.

Why this is not a column on the data
------------------------------------

Today's nearest equivalent is the ``__lodge_policy__`` key inside an entity's
``properties`` JSONB. Anything that can write properties can therefore write the
policy, which is why ``create_entity`` has to reject a reserved key by name and
why an editor could once hide records from their own peers. A marking
lives in its own table with its own authority model, so "the owner rewrites the
classification" is not a thing the schema can express rather than a thing the
code has to remember to refuse.

Why an owner cannot remove one
------------------------------

Four independent layers, and this file is the first two:

1. authority is **per marking** and a project role grants none of it -- holding
   ``admin`` on a project says nothing about whether you may apply or lift
   ``EXPORT_CONTROLLED``, and unlike ``_enforce_export_controls`` there is
   deliberately **no is_admin short circuit**;
2. a ``sealed`` marking needs dual control -- the second signature must be a
   different user, enforced in the service and pinned by a contract;
3. assignments are rows, not JSONB, so removing one is a delete somebody has
   authority for or it does not happen; and
4. a contract makes ``modules/permissions/markings.py`` the only writer.

The three tables
----------------

``access_markings`` is the VOCABULARY. Tenant-scoped, because a classification
scheme belongs to the organisation, and versioned because a decision records the
version it was evaluated under -- changing what ``PII`` blocks must not silently
rewrite the meaning of an audit record written last quarter.

``access_marking_authorities`` is who may operate the marking: grant eligibility
for it, assign it to data, or remove it from data. Three separate booleans
because they are three different authorities. The person who classifies a record
is not automatically the person who may declassify it, and neither is
automatically the person who decides who is cleared to see it.

``access_marking_eligibilities`` is who is CLEARED. ``approved_by`` is NOT NULL:
an eligibility with nobody accountable for it cannot exist, which is the
difference between a clearance and a row somebody inserted.

What is deliberately not here yet
---------------------------------

Assignments -- the marking instances on actual data. They are useless until the
read gate consults them, and shipping a table that records "this record is
restricted" while every read ignores it is precisely the ``0058``/``0270``
failure this program is organised against: an operator-visible protection that
protects nothing. Assignments land with the gate that enforces them.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint, text
from sqlmodel import Field

from backend.migrations.legacy_model_base import LegacySQLModel as SQLModel
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# What KIND of classification this is. Not a permission -- a kind drives
# defaults and reporting ("show me every PHI marking in the tenant"), and the
# compliance regimes an operator has to answer for are the ones worth naming.
# `custom` is the escape hatch, and it is last so nobody reads the list as
# closed.
MARKING_KINDS: tuple[str, ...] = (
    "pii",
    "phi",
    "pci",
    "export_controlled",
    "legal_hold",
    "confidential",
    "custom",
)

# The authorities a principal can hold OVER a marking. Separate columns rather
# than one enum because a principal routinely holds two of the three.
MARKING_AUTHORITY_FLAGS: tuple[str, ...] = ("may_grant", "may_assign", "may_remove")


class AccessMarking(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One classification in a tenant's vocabulary."""

    __tablename__ = "access_markings"
    __table_args__ = (
        # `code` is the stable identifier a policy and an audit record refer to,
        # so it is unique per tenant and immutable in the service. `display_name`
        # is what a human sees and may be reworded freely.
        UniqueConstraint("tenant_id", "code", name="uq_access_marking_tenant_code"),
        Index("ix_access_marking_tenant_kind", "tenant_id", "kind"),
        CheckConstraint(
            f"kind IN ({', '.join(repr(kind) for kind in MARKING_KINDS)})",
            name="ck_access_marking_kind",
        ),
        # A marking whose code is blank or whose name is blank is unusable and
        # unreportable. `reason`/`label` on `__lodge_policy__` were never
        # validated at all, which is how blank ones got there.
        CheckConstraint("length(btrim(code)) > 0", name="ck_access_marking_code_present"),
        CheckConstraint(
            "length(btrim(display_name)) > 0", name="ck_access_marking_display_name_present"
        ),
        # Versions start at 1 and only go up; a decision cites one.
        CheckConstraint("version >= 1", name="ck_access_marking_version_positive"),
    )

    code: str = Field(max_length=64, index=True)
    display_name: str = Field(max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    kind: str = Field(max_length=32)

    # Every block defaults to TRUE. A marking somebody defined and did not
    # finish configuring must restrict rather than permit -- the opposite default
    # would mean a half-created classification silently protects nothing, and the
    # operator would have no way to tell from the list that it is inert.
    blocks_read: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})
    blocks_export: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})
    blocks_embed: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})
    blocks_agent: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})
    blocks_aggregate: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})

    # Whether this marking travels to derived data. A PII marking on a source
    # column should reach the table computed from it; a LEGAL_HOLD on one
    # document arguably should not spread to everything that cites it. The
    # propagation machinery reads this; nothing here enforces it yet.
    propagates: bool = Field(default=True, sa_column_kwargs={"server_default": text("true")})

    # Whether assignments of this marking require dual control to lift.
    sealed_by_default: bool = Field(
        default=False, sa_column_kwargs={"server_default": text("false")}
    )

    version: int = Field(default=1, sa_column_kwargs={"server_default": text("1")})

    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


class AccessMarkingAuthority(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """Who may operate one marking, and in which of the three senses."""

    __tablename__ = "access_marking_authorities"
    __table_args__ = (
        # One row per (marking, principal). NULLS NOT DISTINCT so the two
        # principal columns behave as an exclusive pair: without it a group row
        # (user_id NULL) would never collide with itself and the same group could
        # be granted authority twice.
        UniqueConstraint(
            "marking_id",
            "user_id",
            "group_id",
            name="uq_access_marking_authority_principal",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_access_marking_authority_marking", "marking_id"),
        Index("ix_access_marking_authority_user", "user_id"),
        Index("ix_access_marking_authority_group", "group_id"),
        # Exactly one principal. The same shape `tenant_role_grants` uses, and
        # for the same reason: a row naming both is ambiguous about who was
        # actually granted, and a row naming neither is authority held by nobody.
        CheckConstraint(
            "(user_id IS NULL) <> (group_id IS NULL)",
            name="ck_access_marking_authority_one_principal",
        ),
        # A row that grants none of the three is not authority. It would list in
        # the admin UI as though somebody controls the marking while conferring
        # nothing -- the `role_templates` shape.
        CheckConstraint(
            "may_grant OR may_assign OR may_remove",
            name="ck_access_marking_authority_confers_something",
        ),
    )

    marking_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("access_markings.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
    )
    group_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=True),
    )

    # May decide who is CLEARED for the marking (writes eligibility rows).
    may_grant: bool = Field(default=False, sa_column_kwargs={"server_default": text("false")})
    # May attach the marking to data.
    may_assign: bool = Field(default=False, sa_column_kwargs={"server_default": text("false")})
    # May detach it. Separate from assign on purpose: classifying and
    # declassifying are not the same act, and declassification is the one that
    # loses protection.
    may_remove: bool = Field(default=False, sa_column_kwargs={"server_default": text("false")})

    granted_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


class AccessMarkingEligibility(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """Who is cleared to see data carrying one marking."""

    __tablename__ = "access_marking_eligibilities"
    __table_args__ = (
        UniqueConstraint(
            "marking_id",
            "user_id",
            "group_id",
            name="uq_access_marking_eligibility_principal",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_access_marking_eligibility_marking", "marking_id"),
        Index("ix_access_marking_eligibility_user", "user_id"),
        Index("ix_access_marking_eligibility_group", "group_id"),
        CheckConstraint(
            "(user_id IS NULL) <> (group_id IS NULL)",
            name="ck_access_marking_eligibility_one_principal",
        ),
    )

    marking_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("access_markings.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
    )
    group_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=True),
    )

    # NOT NULL, and `ON DELETE RESTRICT` rather than SET NULL. An eligibility is
    # a decision somebody is accountable for; a clearance whose approver has
    # evaporated is indistinguishable from one nobody ever approved. Deleting the
    # approving user is refused while their approvals stand, which forces an
    # operator to reassign or revoke them deliberately.
    approved_by: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )

    # Free-text justification. Validated non-blank, unlike the `reason` field on
    # `__lodge_policy__` that this replaces.
    justification: Optional[str] = Field(default=None, max_length=2000)


# Where an assignment came from. `manual` is a person classifying something;
# `inherited` and `derived` are written by propagation from a parent assignment;
# `reconciled` is the repair pass; `import` is a bulk load. The distinction is
# load-bearing for removal: a robot may retract what a robot derived, and must
# never retract what a person decided.
MARKING_ORIGINS: tuple[str, ...] = ("manual", "inherited", "derived", "reconciled", "import")


class AccessMarkingAssignment(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One marking attached to one target -- an entity, an asset, or one property.

    Deliberately NOT branch-scoped, and that is a correction to the original
    sketch for this table. A classification that differed between a branch and Main
    would mean branching is a way to read data you are not cleared for: create a
    branch, observe the row without its marking, and the control is gone. It is the
    same reason ``asset_permissions`` and ``tenant_role_grants`` are Main-only --
    authorization must not vary with the branch you happen to be reading in.

    ``property_name`` NULL means the whole object is classified; set means one
    property is. Both live in one table because the read gate asks one question of
    it, and splitting them would mean two queries and two chances to forget one.

    There is no foreign key on ``target_id``. The target is polymorphic across
    entities, relationships and assets, which is the same shape every other
    cross-asset table in this codebase uses. The cost is that a deleted target
    leaves its assignment behind; the reconciler is what collects those, and an
    orphan assignment fails CLOSED (it classifies an id nothing resolves) rather
    than opening anything.
    """

    __tablename__ = "access_marking_assignments"
    __table_args__ = (
        # One assignment per (target, property, marking). NULLS NOT DISTINCT
        # because `property_name` is NULL for an object-level assignment: without
        # it, the same marking could be applied to one object any number of times
        # and removal would have to guess which row it meant.
        UniqueConstraint(
            "target_kind",
            "target_id",
            "property_name",
            "marking_id",
            name="uq_access_marking_assignment_target",
            postgresql_nulls_not_distinct=True,
        ),
        # The read gate's query: "which markings does this set of targets carry".
        # Leading with (target_kind, target_id) is what lets it probe an id list.
        Index(
            "ix_access_marking_assignment_target",
            "target_kind",
            "target_id",
        ),
        Index("ix_access_marking_assignment_marking", "marking_id"),
        Index("ix_access_marking_assignment_parent", "parent_assignment_id"),
        Index("ix_access_marking_assignment_source_edge", "source_edge_id"),
        CheckConstraint(
            f"origin IN ({', '.join(repr(origin) for origin in MARKING_ORIGINS)})",
            name="ck_access_marking_assignment_origin",
        ),
        CheckConstraint(
            "length(btrim(target_kind)) > 0",
            name="ck_access_marking_assignment_target_kind_present",
        ),
        # A derived assignment must say what it was derived FROM, and a manual one
        # must not claim a parent. Without this, propagation output and a human
        # decision become indistinguishable, and the removal rule above -- a robot
        # may only retract what a robot derived -- has nothing to key on.
        CheckConstraint(
            "(origin IN ('inherited', 'derived')) = (parent_assignment_id IS NOT NULL)",
            name="ck_access_marking_assignment_parent_matches_origin",
        ),
    )

    marking_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("access_markings.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    target_kind: str = Field(max_length=64, index=True)
    target_id: uuid.UUID = Field(index=True)
    property_name: Optional[str] = Field(default=None, max_length=200)

    origin: str = Field(default="manual", max_length=16)
    parent_assignment_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("access_marking_assignments.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    source_edge_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_edges.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )

    # Copied from the marking at assignment time rather than read through the FK.
    # A marking's `sealed_by_default` may change later, and an assignment made
    # under dual control must not silently become removable by one person because
    # somebody edited the vocabulary afterwards.
    sealed: bool = Field(default=False, sa_column_kwargs={"server_default": text("false")})

    assigned_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = [
    "MARKING_AUTHORITY_FLAGS",
    "MARKING_KINDS",
    "MARKING_ORIGINS",
    "AccessMarking",
    "AccessMarkingAssignment",
    "AccessMarkingAuthority",
    "AccessMarkingEligibility",
]
