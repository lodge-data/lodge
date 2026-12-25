import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Self

from sqlalchemy import event, text
from sqlmodel import Field, SQLModel

from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.fast_construct import fast_model_construct


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin(SQLModel):
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False, "onupdate": utcnow},
    )


class UUIDMixin(SQLModel):
    id: uuid.UUID = Field(default_factory=new_uuid, primary_key=True)

    @classmethod
    def model_construct(cls, _fields_set: set[str] | None = None, **values: Any) -> Self:
        return fast_model_construct(cls, _fields_set=_fields_set, **values)


class ArchiveMixin(SQLModel):
    """Adds a nullable archived_at timestamp for user-driven asset archival.

    Distinct from :class:`SoftDeleteMixin`: archive is a reversible hide
    the user controls from the workspace UI. Archived rows stay in the
    database indefinitely — no retention sweep — and can be restored by
    clearing ``archived_at``. Listing queries default to filtering
    ``archived_at IS NULL`` and opt in via an ``include_archived`` flag.
    """

    archived_at: Optional[datetime] = Field(default=None, index=True)


class SoftDeleteMixin(SQLModel):
    """Adds a nullable deleted_at timestamp for soft deletion.

    Models that mix this in should have their DELETE endpoints set
    `deleted_at = utcnow()` instead of calling `session.delete()`, and
    their read queries should filter `deleted_at IS NULL` unless the
    caller explicitly asks for deleted rows.

    A background retention job (see `backend/core/ops/retention.py`)
    hard-deletes rows whose `deleted_at` is older than the configured
    retention window.
    """

    deleted_at: Optional[datetime] = Field(default=None, index=True)


class TenantMixin(SQLModel):
    """Adds a tenant_id UUID column for multi-tenant scoping.

    The column is nullable because a NULL tenant is a *supported*
    state: single-tenant deployments and legacy rows carry NULL, and
    :func:`backend.core.auth.project_access.tenant_mismatch` treats a
    NULL project tenant as "visible to everyone" on purpose. The bug
    class this guards is different — a *multi-tenant* request that
    constructs a row and forgets to copy the caller's tenant, so the
    row lands NULL and becomes invisible to that tenant's own
    ``WHERE tenant_id = <uuid>`` reads ("data not persisting").

    :func:`_stamp_tenant_from_scope` closes that by filling a missing
    ``tenant_id`` from the ambient request scope at insert time. It
    never overwrites an explicit value and never rejects a NULL, so it
    cannot break the legitimate NULL-tenant states above. No FK
    attached — the column is UUID-typed so a FK can be introduced
    later without a type change.
    """

    tenant_id: Optional[uuid.UUID] = Field(default=None, index=True)


class ProjectBranchMixin(SQLModel):
    """Namespace project-owned mutable state to Main or one project branch."""

    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        ondelete="CASCADE",
        index=True,
    )


def _stamp_tenant_from_scope(_mapper: Any, _connection: Any, target: Any) -> None:
    """Mapper-level ``before_insert`` hook for every TenantMixin model.

    Fires for all ORM insert paths, including relationship-cascade
    adds, so a request handler that omits ``tenant_id`` still persists
    the caller's tenant instead of NULL. Deliberately does nothing
    when there is no ambient scope (background jobs without a
    ``tenant_scope(...)`` wrapper, single-tenant installs): those must
    pass ``tenant_id`` explicitly, and the tests in
    ``backend/tests/contracts/access/test_tenant_write_stamp_contract.py``
    pin this behavior. Bulk/Core inserts (``session.execute(insert(...))``,
    COPY) bypass mapper events and stamp ``tenant_id`` at the call site.
    """
    if target.tenant_id is not None:
        return
    ambient = get_tenant_id()
    if ambient is not None:
        target.tenant_id = ambient


event.listen(TenantMixin, "before_insert", _stamp_tenant_from_scope, propagate=True)


def stamp_tenant_from_project(_mapper: Any, connection: Any, target: Any) -> None:
    """``before_insert`` hook for project grant rows (memberships, group grants).

    A grant's tenant is its project's tenant, whatever scope is ambient and
    whether or not the writer passed one: member lookups match on the project's
    tenant, so a row stamped NULL (no ambient scope) or with another ambient
    tenant would be a grant that never resolves.
    """
    target.tenant_id = connection.execute(
        text("SELECT tenant_id FROM projects WHERE id = :project_id"),
        {"project_id": target.project_id},
    ).scalar_one_or_none()
