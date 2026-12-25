from enum import StrEnum


class HistorySummaryRequestValueFieldsType0Item(StrEnum):
    COUNT = "count"
    FIRST = "first"
    LAST = "last"
    MAX = "max"
    MEAN = "mean"
    MIN = "min"
    NUMERIC_COUNT = "numeric_count"
    SOURCE_REF_IDS = "source_ref_ids"
    SUM = "sum"

    def __str__(self) -> str:
        return str(self.value)
