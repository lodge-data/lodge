from enum import StrEnum


class TimeSeriesCohortRequestView(StrEnum):
    FULL = "full"
    SUMMARY = "summary"

    def __str__(self) -> str:
        return str(self.value)
