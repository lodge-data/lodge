from enum import StrEnum


class SummaryTransitionsOrderBy(StrEnum):
    END = "end"
    START = "start"

    def __str__(self) -> str:
        return str(self.value)
