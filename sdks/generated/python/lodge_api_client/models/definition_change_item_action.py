from enum import StrEnum


class DefinitionChangeItemAction(StrEnum):
    CONFLICT = "conflict"
    INSTALL = "install"
    NEEDS_FIT = "needs_fit"
    REVIEW = "review"
    UPDATE = "update"

    def __str__(self) -> str:
        return str(self.value)
