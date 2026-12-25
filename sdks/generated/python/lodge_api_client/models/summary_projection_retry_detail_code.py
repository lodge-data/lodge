from enum import StrEnum


class SummaryProjectionRetryDetailCode(StrEnum):
    SUMMARY_PROJECTION_UNAVAILABLE = "summary_projection_unavailable"
    SUMMARY_PROJECTION_WARMING = "summary_projection_warming"

    def __str__(self) -> str:
        return str(self.value)
