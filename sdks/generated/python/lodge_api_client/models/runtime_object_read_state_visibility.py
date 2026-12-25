from enum import StrEnum


class RuntimeObjectReadStateVisibility(StrEnum):
    ACCESSIBLE = "accessible"
    WITHHELD = "withheld"

    def __str__(self) -> str:
        return str(self.value)
