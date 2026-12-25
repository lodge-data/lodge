from enum import StrEnum


class ModelRuntimeOptionReadWorkload(StrEnum):
    JOB = "job"
    ONLINE_INFERENCE = "online_inference"

    def __str__(self) -> str:
        return str(self.value)
