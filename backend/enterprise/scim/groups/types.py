"""SCIM Group service constants and exceptions."""

_MAX_MEMBERS_PER_GROUP = 10000


class TooManyMembersError(ValueError):
    """Raised when a Group push exceeds ``_MAX_MEMBERS_PER_GROUP``."""
