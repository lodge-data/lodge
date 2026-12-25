"""Shared person-like entity type policy for resolution safety checks."""

from __future__ import annotations

PERSON_LIKE_ENTITY_TYPES = ("author", "person")


def is_person_like_entity_type(entity_type: str | None) -> bool:
    return str(entity_type or "").strip().lower() in PERSON_LIKE_ENTITY_TYPES


__all__ = ["PERSON_LIKE_ENTITY_TYPES", "is_person_like_entity_type"]
