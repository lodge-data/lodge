from enum import StrEnum


class IdentifierResolveItemReasonType0(StrEnum):
    INVALID_VALUE = "invalid_value"
    NO_LIVE_MATCH = "no_live_match"

    def __str__(self) -> str:
        return str(self.value)
