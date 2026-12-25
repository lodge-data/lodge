from enum import StrEnum


class CommittedResolutionReviewAction(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"
    SPECIALIZE = "specialize"

    def __str__(self) -> str:
        return str(self.value)
