"""Rules that fire operations when an operational object changes.

A rule is flat: trigger, condition, effect. It is evaluated for **one object
at a time**, which is the whole point -- a managed pipeline processes a batch
and one item's pending approval freezes the rest, while a lifecycle is made of
objects that move independently.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.core.auth.api_key_origin import register_api_key_origin
from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

#: How a rule is woken.
#:
#: ``state_dwell`` anchors on an object already in a state, so it can never
#: *begin* anything; ``schedule`` is the ignition for work that originates
#: neither from inbound data nor from a human.
#:
#: The three ``zone_*`` kinds are woken by the geofence sweep rather than by an
#: event or a clock: the world moved, nothing in Lodge was written, and the
#: only way to notice is to ask where things are now. They mirror the state
#: trio exactly -- entered/exited are edges, dwell is an anchor on something
#: already inside -- because an author who has written one lifecycle rule
#: should not have to learn a second vocabulary to write a fence rule.
#:
#: Any change here must land in ``ck_operational_rule_trigger_kind`` below IN
#: THE SAME EDIT. A kind the tuple allows and the CHECK rejects is a rule that
#: validates in Python and 500s at flush.
RULE_TRIGGER_KINDS = (
    "state_entered",
    "state_dwell",
    "property_changed",
    "operation_outcome",
    "schedule",
    "zone_entered",
    "zone_exited",
    "zone_dwell",
)

#: One effect per rule, deliberately. It keeps every firing attributable to
#: exactly one operation run, which is what makes the audit chain readable and
#: the occurrence key meaningful. Multi-step sequences are chained rules linked
#: by state, which is also how a lifecycle reads most naturally.
RULE_EFFECT_KINDS = ("propose_operation", "execute_operation")

#: Terminal unless retried.
RULE_FIRING_STATUSES = ("succeeded", "failed", "skipped")

#: How loudly this rule's firings ask to be looked at. Categorical, ordered,
#: and deliberately the same three words ``modules/alerting`` uses for oncall
#: webhooks -- one vocabulary for "how bad", even though the two planes never
#: touch (that one is keyed on a task name and addresses operators; this one is
#: keyed on an object and addresses the person looking at the map).
#:
#: There is no numeric score here and there must never be one. A rule's author
#: declares what a firing MEANS; the runtime escalates from that declaration by
#: fixed rules (``modules/ontology/rules/severity``), and a number would invite
#: both a threshold and an average, neither of which is a fact about anything.
RULE_SEVERITIES = ("info", "warning", "critical")

#: The severity a rule has unless its author says otherwise. ``warning`` rather
#: than ``info``: a rule exists because somebody wanted to be told, so the
#: quietest level has to be chosen deliberately rather than fallen into.
DEFAULT_RULE_SEVERITY = "warning"


class OperationalRule(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """One trigger/condition/effect rule over an operational entity type."""

    __tablename__ = "operational_rules"
    __table_args__ = (
        CheckConstraint(
            "trigger_kind IN ('state_entered','state_dwell','property_changed',"
            "'operation_outcome','schedule','zone_entered','zone_exited','zone_dwell')",
            name="ck_operational_rule_trigger_kind",
        ),
        CheckConstraint(
            "effect_kind IN ('propose_operation','execute_operation')",
            name="ck_operational_rule_effect_kind",
        ),
        CheckConstraint(
            "severity IN ('info','warning','critical')",
            name="ck_operational_rule_severity",
        ),
        Index(
            "ix_operational_rules_dispatch",
            "tenant_id",
            "project_id",
            "trigger_kind",
            "enabled",
        ),
        Index(
            "ix_operational_rules_branch",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    entity_type: str = Field(max_length=64, index=True)
    trigger_kind: str = Field(max_length=32)
    trigger_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: Same filter vocabulary the ontology query node uses, so authoring one
    #: teaches you the other.
    condition: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    effect_kind: str = Field(default="propose_operation", max_length=32)
    operation_type_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_type_definitions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    parameter_bindings: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    enabled: bool = Field(default=False)
    #: DECLARED severity: what the author says a firing of this rule means.
    #: The runtime may escalate it and never de-escalates it; see
    #: ``modules/ontology/rules/severity.effective_severity``.
    #:
    #: The ``server_default`` is on the COLUMN, not only on the Python side.
    #: ``core/io/postgres_copy.copy_insert_values`` writes whichever columns it
    #: was handed, so a NOT NULL column whose default lives only in the model
    #: fails that COPY with a NotNullViolation the moment a bulk writer omits
    #: it -- and the model's own ``sa_column`` is what carries the default into
    #: the tables tests create from metadata rather than from migrations. Both
    #: halves are required; 0405 and 0428 learned this the same way.
    severity: str = Field(
        default=DEFAULT_RULE_SEVERITY,
        sa_column=Column(
            String(16),
            nullable=False,
            server_default=DEFAULT_RULE_SEVERITY,
        ),
    )
    #: Schedule cursor. Advanced only after the firing row commits, so a crash
    #: re-serves the bucket rather than skipping it.
    timezone_name: str = Field(default="UTC", max_length=64)
    last_fired_bucket: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    next_fire_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True, index=True)
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    project_branch_id: Optional[uuid.UUID] = Field(default=None)
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    OperationalRule,
    content_columns=(
        "name",
        "description",
        "entity_type",
        "trigger_kind",
        "trigger_config",
        "condition",
        "effect_kind",
        "operation_type_id",
        "parameter_bindings",
        "enabled",
    ),
)


class OperationalRuleFiring(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One rule firing, claimed by its occurrence.

    ``occurrence_key`` is NOT NULL and carries the whole idempotency contract.
    Keying on ``(rule_id, entity_id, state_entered_at)`` would not work:
    Postgres treats NULLs as distinct, so every trigger kind without a
    meaningful entry timestamp -- property_changed, operation_outcome,
    schedule -- would duplicate without limit. No nullable column participates
    in the unique key.

    The claim and the operation run it produces are written in one
    transaction. If the claim committed first and the worker died, the
    occurrence would be consumed and the work silently lost.
    """

    __tablename__ = "operational_rule_firings"
    __table_args__ = (
        # NULLS NOT DISTINCT is load-bearing, not decoration. The branch
        # column is nullable because Main is NULL, and a plain unique key
        # treats every Main row as distinct -- which is the exact trap that
        # made (rule, entity, state_entered_at) unusable in the first place.
        Index(
            "uq_operational_rule_firing",
            "rule_id",
            "occurrence_key",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('succeeded','failed','skipped')",
            name="ck_operational_rule_firing_status",
        ),
        Index("ix_operational_rule_firings_rule", "rule_id", "created_at"),
        Index("ix_operational_rule_firings_entity", "entity_id", "created_at"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    rule_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("operational_rules.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=True),
    )
    occurrence_key: str = Field(max_length=512)
    status: str = Field(default="succeeded", max_length=32)
    operation_run_id: Optional[uuid.UUID] = Field(default=None, index=True)
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    retry_count: int = Field(default=0)
    project_branch_id: Optional[uuid.UUID] = Field(default=None)


class OperationalRuleDispatchCursor(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The rule dispatcher's watermark: a Main-stream outbox ``sequence``.

    Why a sequence and not a timestamp is explained in
    ``backend/modules/ontology/rules/dispatch.py``. The retired timestamp
    columns ``last_emitted_at`` and ``last_event_id`` stay in the table until
    no deployed release reads them (expand/contract).
    """

    __tablename__ = "operational_rule_dispatch_cursors"
    __table_args__ = (UniqueConstraint("project_id", name="uq_operational_rule_cursor_project"),)

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    last_sequence: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
