from enum import StrEnum


class HistorySummaryRequestWireFormat(StrEnum):
    COLUMNAR = "columnar"
    COMPACT = "compact"
    OBJECTS = "objects"

    def __str__(self) -> str:
        return str(self.value)
