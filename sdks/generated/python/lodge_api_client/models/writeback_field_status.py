from enum import StrEnum


class WritebackFieldStatus(StrEnum):
    BLOCKED = "blocked"
    READ_ONLY = "read_only"
    WRITES = "writes"

    def __str__(self) -> str:
        return str(self.value)
