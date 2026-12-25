from enum import StrEnum


class CreateDimensionKind(StrEnum):
    MARKING = "marking"
    SCOPE = "scope"

    def __str__(self) -> str:
        return str(self.value)
