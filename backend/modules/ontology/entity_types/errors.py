"""The errors entity-type validation raises.

Their own module so the validators split out of ``validation`` (parent types,
operational config, shape style) can raise them without importing the module
that orchestrates them.
"""

from __future__ import annotations


class DuplicateNameError(ValueError):
    """Raised when (tenant_id, project_id, name) is already taken."""


class InvalidPropertyError(ValueError):
    """Raised when a property dict fails shape validation."""


class InvalidStratumError(InvalidPropertyError):
    """Raised when ``stratum`` isn't one of the allowed layers.

    Subclasses :class:`InvalidPropertyError` so the admin API's
    existing 422 handler surfaces it without a new mapping.
    """


class InvalidParentTypeError(InvalidPropertyError):
    """Raised when ``parent_type`` references a missing/deprecated
    type, crosses strata, or would create a cycle in the type DAG.

    Subclasses :class:`InvalidPropertyError` so the admin API's
    existing 422 handler surfaces it without a new mapping.
    """


__all__ = [
    "DuplicateNameError",
    "InvalidParentTypeError",
    "InvalidPropertyError",
    "InvalidStratumError",
]
