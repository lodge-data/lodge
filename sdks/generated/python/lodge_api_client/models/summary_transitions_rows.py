from enum import StrEnum


class SummaryTransitionsRows(StrEnum):
    ALL = "all"
    MOVES = "moves"
    NONE = "none"

    def __str__(self) -> str:
        return str(self.value)
