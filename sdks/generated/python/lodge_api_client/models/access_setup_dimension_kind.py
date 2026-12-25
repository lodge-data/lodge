from enum import StrEnum


class AccessSetupDimensionKind(StrEnum):
    MARKING = "marking"
    SCOPE = "scope"

    def __str__(self) -> str:
        return str(self.value)
