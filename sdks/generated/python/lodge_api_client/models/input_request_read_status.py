from enum import StrEnum


class InputRequestReadStatus(StrEnum):
    ANSWERED = "answered"
    DISMISSED = "dismissed"
    PENDING = "pending"

    def __str__(self) -> str:
        return str(self.value)
