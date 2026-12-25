from enum import StrEnum


class FileChangeItemConflictType0(StrEnum):
    BOTH_ADDED = "both_added"
    BOTH_CHANGED = "both_changed"
    TEMPLATE_DELETED = "template_deleted"
    YOU_DELETED = "you_deleted"

    def __str__(self) -> str:
        return str(self.value)
