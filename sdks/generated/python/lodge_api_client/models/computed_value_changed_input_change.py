from enum import StrEnum


class ComputedValueChangedInputChange(StrEnum):
    PROPERTIES_CHANGED = "properties_changed"
    UNAVAILABLE = "unavailable"
    VALID_TIME_CHANGED = "valid_time_changed"

    def __str__(self) -> str:
        return str(self.value)
