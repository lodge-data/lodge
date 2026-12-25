"""Shared OIDC authentication types."""

from enum import StrEnum


class OIDCRejectionReason(StrEnum):
    """Machine-readable reasons for an OIDC sign-in rejection.

    Stored as ``details["reason"]`` on the audit-log row, so the audit
    dashboard and downstream tooling can filter on a stable vocabulary.
    Add new values here as new rejection paths are introduced; never
    inline a raw string at a call site.
    """

    EMAIL_DOMAIN_NOT_ALLOWED = "email_domain_not_allowed"
    GOOGLE_HD_NOT_ALLOWED = "google_hd_not_allowed"
    GROUP_NOT_ALLOWED = "group_not_allowed"
    MFA_REQUIRED = "mfa_required"
    INVITATION_REQUIRED = "invitation_required"
    AUTO_CREATE_DISABLED = "auto_create_disabled"
    USER_DEACTIVATED = "user_deactivated"
    CAPACITY_LIMIT_EXCEEDED = "capacity_limit_exceeded"
    CROSS_TENANT_IDENTITY_CONFLICT = "cross_tenant_identity_conflict"


class OIDCScopeRejected(ValueError):
    """Raised when IdP auth succeeds but Lodge-side policy blocks sign-in."""

    def __init__(self, reason: OIDCRejectionReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
