"""Errors raised by the reviewed entity-resolution decision service."""

from __future__ import annotations


class ResolutionDecisionError(ValueError):
    """Base class for resolution decision failures."""


class ResolutionDecisionNotFoundError(ResolutionDecisionError):
    """Raised when a decision does not exist in the caller's tenant."""


class InvalidResolutionDecisionError(ResolutionDecisionError):
    """Raised when a decision cannot transition as requested."""


__all__ = [
    "ResolutionDecisionError",
    "ResolutionDecisionNotFoundError",
    "InvalidResolutionDecisionError",
]
