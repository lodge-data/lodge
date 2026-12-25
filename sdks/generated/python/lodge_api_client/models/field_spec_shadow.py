from enum import StrEnum


class FieldSpecShadow(StrEnum):
    COUNT = "count"
    FIRST = "first"
    LATEST = "latest"
    MAX = "max"
    MEAN = "mean"
    MIN = "min"
    SUM = "sum"

    def __str__(self) -> str:
        return str(self.value)
