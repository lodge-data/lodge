from enum import StrEnum


class AccessChangeStatus(StrEnum):
    APPLIED = "applied"
    PENDING = "pending"
    REJECTED = "rejected"
    REVERTED = "reverted"

    def __str__(self) -> str:
        return str(self.value)
