from enum import StrEnum


class EntityResolutionContractUpdateStrategyType0(StrEnum):
    DETERMINISTIC_ONLY = "deterministic_only"
    DISABLED = "disabled"
    PROBABILISTIC_AUTO = "probabilistic_auto"
    QA_SAMPLE = "qa_sample"

    def __str__(self) -> str:
        return str(self.value)
