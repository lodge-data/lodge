"""SCIM Group service package facade."""

from .grants import _apply_mapping_grants, revoke_admin_if_safe
from .members import _resolve_member_user_ids, _sync_lodge_group_members
from .operations import delete_group_from_scim, list_groups_for_scim, upsert_group_from_scim
from .resources import SCIM_GROUP_SCHEMA, group_to_scim_resource
from .types import _MAX_MEMBERS_PER_GROUP, TooManyMembersError

__all__ = [
    "SCIM_GROUP_SCHEMA",
    "TooManyMembersError",
    "_MAX_MEMBERS_PER_GROUP",
    "_apply_mapping_grants",
    "_resolve_member_user_ids",
    "_sync_lodge_group_members",
    "delete_group_from_scim",
    "group_to_scim_resource",
    "list_groups_for_scim",
    "revoke_admin_if_safe",
    "upsert_group_from_scim",
]
