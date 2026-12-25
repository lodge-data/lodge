from enum import StrEnum


class Freshness(StrEnum):
    FRESH = "fresh"
    RECENT = "recent"
    STALE = "stale"

    def __str__(self) -> str:
        return str(self.value)
