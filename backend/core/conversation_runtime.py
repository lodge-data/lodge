"""Stable keys for runtime state owned by a conversation."""

from __future__ import annotations

import uuid


def conversation_runtime_key(namespace: str, identifier: str | uuid.UUID) -> str:
    """Key state by globally unique conversation/request identity, not checkout."""

    return f"{namespace}:{identifier}"


__all__ = ["conversation_runtime_key"]
