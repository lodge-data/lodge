from enum import StrEnum


class RejectedMessageReadDisposition(StrEnum):
    IGNORED = "ignored"
    REJECTED = "rejected"

    def __str__(self) -> str:
        return str(self.value)
