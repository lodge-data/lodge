from enum import StrEnum


class DependencyChangeItemStatus(StrEnum):
    ADDED = "added"
    CONFLICT = "conflict"
    REMOVED = "removed"
    UPDATED = "updated"

    def __str__(self) -> str:
        return str(self.value)
