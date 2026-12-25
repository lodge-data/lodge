from enum import StrEnum


class HistorySummaryRequestTimestampMode(StrEnum):
    ALL = "all"
    BOUNDS = "bounds"
    NONE = "none"

    def __str__(self) -> str:
        return str(self.value)
