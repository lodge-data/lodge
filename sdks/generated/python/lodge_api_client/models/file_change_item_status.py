from enum import StrEnum


class FileChangeItemStatus(StrEnum):
    ADDED = "added"
    CONFLICT = "conflict"
    MERGED = "merged"
    REMOVED = "removed"
    UPDATED = "updated"

    def __str__(self) -> str:
        return str(self.value)
