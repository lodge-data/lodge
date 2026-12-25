from enum import StrEnum


class SpotCheckPersonLineChangeType0(StrEnum):
    GAINS = "gains"
    LOSES = "loses"

    def __str__(self) -> str:
        return str(self.value)
