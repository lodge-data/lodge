"""SCIM 2.0 provisioning support.

System for Cross-domain Identity Management — the standard IdPs use to
push user lifecycle (create / deactivate / delete) downstream. Distinct
from interactive sign-in, which gates user-initiated login; SCIM is admin-initiated
at the IdP and pushes to us.

Scope:

- Users (POST/PATCH/DELETE)
- Groups (POST/PATCH/DELETE) — pushes are cached in
  ``scim_idp_groups`` for the drift report and evaluated against
  ``scim_group_role_mappings`` to apply admin / project-role grants.
- PATCH only for partial updates (most IdPs use PATCH not PUT).
- Bearer token auth via ``LODGE_SCIM_AUTH_TOKEN`` env var.
- Soft-delete on User DELETE (sets ``is_active=false``).
- Group DELETE removes the snapshot row but leaves the matching
  mapping intact so the operator sees it in the drift report
  before deciding whether to clean it up.
"""

from backend.enterprise.scim.groups import (
    delete_group_from_scim,
    group_to_scim_resource,
    list_groups_for_scim,
    upsert_group_from_scim,
)
from backend.enterprise.scim.service import (
    create_user_from_scim,
    list_users_for_scim,
    patch_user_from_scim,
    soft_delete_user_for_scim,
    user_to_scim_resource,
)

__all__ = [
    "create_user_from_scim",
    "delete_group_from_scim",
    "group_to_scim_resource",
    "list_groups_for_scim",
    "list_users_for_scim",
    "patch_user_from_scim",
    "soft_delete_user_for_scim",
    "upsert_group_from_scim",
    "user_to_scim_resource",
]
