from enum import StrEnum


class OperationApprovalPolicyReviewDecisionsType0Item(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_REVISION = "request_revision"

    def __str__(self) -> str:
        return str(self.value)
