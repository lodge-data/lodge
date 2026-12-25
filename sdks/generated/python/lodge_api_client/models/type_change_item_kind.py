from enum import StrEnum


class TypeChangeItemKind(StrEnum):
    ENTITY_TYPE = "entity type"
    RELATIONSHIP_TYPE = "relationship type"

    def __str__(self) -> str:
        return str(self.value)
