from enum import StrEnum


class ComputedValueProducerKind(StrEnum):
    OPERATION_RUN = "operation_run"
    PIPELINE_RUN = "pipeline_run"

    def __str__(self) -> str:
        return str(self.value)
