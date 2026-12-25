"""OIDC authentication package facade."""

from .claims import (
    _check_oidc_allowlists,
    _compute_admin_from_groups,
    _extract_amr,
    _extract_groups,
    _find_active_invitation,
    _normalize_claim_to_set,
    _normalize_group_set,
)
from .oauth_client import configure_oidc, oauth
from .provider import OIDCAuthProvider
from .types import OIDCRejectionReason, OIDCScopeRejected

__all__ = [
    "OIDCAuthProvider",
    "OIDCRejectionReason",
    "OIDCScopeRejected",
    "_check_oidc_allowlists",
    "_compute_admin_from_groups",
    "_extract_amr",
    "_extract_groups",
    "_find_active_invitation",
    "_normalize_claim_to_set",
    "_normalize_group_set",
    "configure_oidc",
    "oauth",
]
