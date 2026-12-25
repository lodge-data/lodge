from enum import StrEnum


class IdentifierResolveItemStatus(StrEnum):
    AMBIGUOUS = "ambiguous"
    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"

    def __str__(self) -> str:
        return str(self.value)
