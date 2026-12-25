from enum import StrEnum


class ModelRuntimeOptionReadAvailability(StrEnum):
    AVAILABLE = "available"
    CHECKED_AT_LAUNCH = "checked_at_launch"

    def __str__(self) -> str:
        return str(self.value)
