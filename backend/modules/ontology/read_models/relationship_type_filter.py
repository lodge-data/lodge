"""How the canonical relationship SQL tests a relationship type."""

from __future__ import annotations


class RelationshipTypeFilter:
    """One type, or any of several.

    A single-type filter binds ``:<bind>``, ``relationship_type`` by default
    (``NULL`` is no filter); a statement that embeds the read model more than
    once names a bind for each. ``any_of`` binds ``:relationship_types``, a
    non-empty ``text[]`` allowlist, so a read of several types is one statement
    rather than one per type.
    """

    def __init__(self, *, any_of: bool, bind: str = "relationship_type") -> None:
        self.any_of = any_of
        self.bind = bind

    @property
    def absent(self) -> str:
        """True when no type filter applies."""

        return "FALSE" if self.any_of else f":{self.bind} IS NULL"

    @property
    def present(self) -> str:
        return "TRUE" if self.any_of else f":{self.bind} IS NOT NULL"

    def matches(self, expression: str) -> str:
        if self.any_of:
            return f"{expression} = ANY(CAST(:relationship_types AS text[]))"
        return f"{expression} = :{self.bind}"


SINGLE_TYPE = RelationshipTypeFilter(any_of=False)
ANY_OF_TYPES = RelationshipTypeFilter(any_of=True)

__all__ = ["ANY_OF_TYPES", "SINGLE_TYPE", "RelationshipTypeFilter"]
