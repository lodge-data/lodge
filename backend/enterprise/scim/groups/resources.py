"""SCIM Group resource rendering."""

from __future__ import annotations

from typing import Any

from backend.models.access.scim_idp_groups import ScimIdpGroup

SCIM_GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"


def group_to_scim_resource(snapshot: ScimIdpGroup, base_url: str) -> dict[str, Any]:
    """Render a cached IdP-group snapshot as a SCIM 2.0 Group resource."""
    return {
        "schemas": [SCIM_GROUP_SCHEMA],
        "id": str(snapshot.id),
        "externalId": snapshot.idp_group_id,
        "displayName": snapshot.display_name or snapshot.idp_group_id,
        "members": [{"value": uid, "type": "User"} for uid in snapshot.member_user_ids],
        "meta": {
            "resourceType": "Group",
            "created": snapshot.created_at.isoformat() if snapshot.created_at else None,
            "lastModified": snapshot.updated_at.isoformat() if snapshot.updated_at else None,
            "location": f"{base_url.rstrip('/')}/Groups/{snapshot.id}",
        },
    }
