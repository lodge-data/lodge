from enum import StrEnum


class TypeChangeItemAction(StrEnum):
    APPLY = "apply"
    REVIEW = "review"

    def __str__(self) -> str:
        return str(self.value)
