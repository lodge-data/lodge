"""Refusals an app template publish or install raises. Messages are shown to the caller."""

from __future__ import annotations


class AppTemplateError(ValueError):
    """The request cannot be carried out as asked (HTTP 400)."""


class AppTemplateNotFound(LookupError):
    """No template the caller may install or manage (HTTP 404)."""


class AppTemplateForbidden(AppTemplateError):
    """The caller lacks a specific authority the message names (HTTP 403)."""


class AppTemplateConflict(AppTemplateError):
    """The request conflicts with the current state, such as a selected branch (HTTP 409)."""
