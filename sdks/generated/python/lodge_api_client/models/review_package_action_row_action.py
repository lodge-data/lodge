from enum import StrEnum


class ReviewPackageActionRowAction(StrEnum):
    ACCEPT_DECISION = "accept_decision"
    REJECT_DECISION = "reject_decision"

    def __str__(self) -> str:
        return str(self.value)
