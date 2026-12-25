"""Groups API package."""

from fastapi import APIRouter

from backend.api.groups.admin import (
    add_group_member_endpoint,
    create_group_endpoint,
    delete_group_endpoint,
    list_all_groups,
    list_group_members_endpoint,
    list_group_project_grants_endpoint,
    remove_group_member_endpoint,
)
from backend.api.groups.admin import router as admin_router
from backend.api.groups.project_grants import (
    list_project_group_grants_endpoint,
    revoke_project_group_grant,
    upsert_project_group_grant,
)
from backend.api.groups.project_grants import router as project_grants_router
from backend.api.groups.schemas import (
    GrantUpsert,
    GroupCreate,
    GroupMemberAdd,
    GroupMemberOut,
    GroupOut,
    GroupProjectGrantOut,
    ProjectGroupGrantListResponse,
    ProjectGroupGrantOut,
)

router = APIRouter()
router.include_router(admin_router)
router.include_router(project_grants_router)

__all__ = [
    "GrantUpsert",
    "GroupCreate",
    "GroupMemberAdd",
    "GroupMemberOut",
    "GroupOut",
    "GroupProjectGrantOut",
    "ProjectGroupGrantListResponse",
    "ProjectGroupGrantOut",
    "add_group_member_endpoint",
    "create_group_endpoint",
    "delete_group_endpoint",
    "list_all_groups",
    "list_group_members_endpoint",
    "list_group_project_grants_endpoint",
    "list_project_group_grants_endpoint",
    "remove_group_member_endpoint",
    "revoke_project_group_grant",
    "router",
    "upsert_project_group_grant",
]
