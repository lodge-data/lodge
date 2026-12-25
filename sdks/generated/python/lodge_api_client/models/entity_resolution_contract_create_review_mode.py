from enum import StrEnum


class EntityResolutionContractCreateReviewMode(StrEnum):
    LLM = "llm"
    MANUAL = "manual"

    def __str__(self) -> str:
        return str(self.value)
