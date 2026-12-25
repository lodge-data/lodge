from enum import StrEnum


class WritebackReviewScope(StrEnum):
    APP = "app"
    PROJECT = "project"
    RESTRICTED = "restricted"

    def __str__(self) -> str:
        return str(self.value)
