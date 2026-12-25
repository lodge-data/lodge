"""Schemas for group and project group-grant routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class GroupOut(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID] = None
    name: str
    description: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    member_count: int = 0
    project_grant_count: int = 0


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=4096)
    # The organization the group belongs to. Tenant administrators always
    # create groups in their own organization; a system administrator, who
    # has none, names it here.
    tenant_id: Optional[uuid.UUID] = None


class GroupTenantAssign(BaseModel):
    tenant_id: uuid.UUID


class GroupMemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: Optional[str]
    display_name: Optional[str]
    added_by: Optional[uuid.UUID]
    added_at: datetime


class GroupMemberAdd(BaseModel):
    user_id: uuid.UUID


class ProjectGroupGrantOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    group_name: Optional[str]
    role: str
    role_id: uuid.UUID
    role_name: str
    added_by: Optional[uuid.UUID]
    added_at: datetime


class ProjectGroupGrantListResponse(BaseModel):
    grants: list[ProjectGroupGrantOut]
    roles: list[str]
    role_options: list["ProjectGrantRoleOption"]


class ProjectGrantRoleOption(BaseModel):
    id: uuid.UUID
    name: str
    builtin: bool


class GrantUpsert(BaseModel):
    group_id: uuid.UUID
    role: Optional[str] = None
    role_id: Optional[uuid.UUID] = None


class GroupProjectGrantOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: Optional[str]
    role: str
    role_id: uuid.UUID
    role_name: Optional[str]
    added_by: Optional[uuid.UUID]
    added_at: datetime
    # Whether the caller may change or revoke this grant: the same checks the
    # POST/DELETE /projects/{id}/group-grants routes enforce.
    can_manage: bool


__all__ = [
    "GrantUpsert",
    "GroupCreate",
    "GroupMemberAdd",
    "GroupMemberOut",
    "GroupOut",
    "GroupProjectGrantOut",
    "ProjectGroupGrantListResponse",
    "ProjectGroupGrantOut",
    "ProjectGrantRoleOption",
]
