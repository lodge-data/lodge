from enum import StrEnum


class EntityBatchRefStatus(StrEnum):
    LIVE = "live"
    NOT_FOUND = "not_found"
    REDIRECT = "redirect"
    TOMBSTONE = "tombstone"

    def __str__(self) -> str:
        return str(self.value)
