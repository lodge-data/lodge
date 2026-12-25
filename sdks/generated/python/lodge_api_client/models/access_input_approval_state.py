from enum import StrEnum


class AccessInputApprovalState(StrEnum):
    APPROVED = "approved"
    IN_REVIEW = "in_review"
    MISSING = "missing"
    NOT_NEEDED = "not_needed"

    def __str__(self) -> str:
        return str(self.value)
