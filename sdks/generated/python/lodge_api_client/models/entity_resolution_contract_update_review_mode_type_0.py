from enum import StrEnum


class EntityResolutionContractUpdateReviewModeType0(StrEnum):
    LLM = "llm"
    MANUAL = "manual"

    def __str__(self) -> str:
        return str(self.value)
