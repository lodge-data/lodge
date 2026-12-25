from enum import StrEnum


class GetEntityTimeseriesGranularity(StrEnum):
    DAY = "day"
    HOUR = "hour"
    MINUTE = "minute"
    MONTH = "month"
    RAW = "raw"
    YEAR = "year"

    def __str__(self) -> str:
        return str(self.value)
