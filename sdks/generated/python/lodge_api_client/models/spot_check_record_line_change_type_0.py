from enum import StrEnum


class SpotCheckRecordLineChangeType0(StrEnum):
    GAINS = "gains"
    LOSES = "loses"

    def __str__(self) -> str:
        return str(self.value)
