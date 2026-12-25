"""The error a refused definition copy raises."""

from __future__ import annotations


class DefinitionCopyError(ValueError):
    """The template cannot be copied. The message says why and is shown to operators."""
