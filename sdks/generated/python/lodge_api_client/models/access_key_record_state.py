from enum import StrEnum


class AccessKeyRecordState(StrEnum):
    ARCHIVED = "archived"
    CURRENT = "current"
    MERGED = "merged"
    UNAVAILABLE = "unavailable"

    def __str__(self) -> str:
        return str(self.value)
